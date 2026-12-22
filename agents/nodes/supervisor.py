"""Support Supervisor graph nodes — P10-2 (CLAUDE.md §7.1, §7.3; F2/F3/F11, N4).

Three nodes, one specialist (:class:`~agents.specialists.supervisor.SupportSupervisorAgent`):

======================  ==========================================================  ======
node                    what it writes back                                         F
======================  ==========================================================  ======
``understand_ticket``   ``classification`` + ``errors``                             F2
``classify_severity``   ``severity`` + the category already in state                F3
``ticket_summary``      ``summary``, and the ticket's own fields                    F11
======================  ==========================================================  ======

The node contract (CLAUDE.md §7.3): read the state, ask the specialist, trace,
return a **partial** dict.  Nothing here does SQL, nothing here calls a tool,
and nothing here decides policy — the rules in :mod:`agents.rules` already ran
inside the specialist, and this module only carries their answers into state.

Two of the three nodes degrade instead of failing, because a customer's ticket
must not be lost to a logging or database problem:

* a failed injection scan is **not** a failed node (N4's advisory signal is
  still unknown, and ``assess_risk`` treats an absent scan as "not raised");
* a failed ticket write is an appended ``errors`` entry — the run continues and
  ``workflow_runs.state`` still holds the summary, so the ticket is reconciled
  on the next read rather than the run being thrown away.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from agents.nodes.tracing import record_llm, tracer_for
from agents.specialists import SupportSupervisorAgent
from backend.app.core.database import get_sync_engine
from backend.app.core.guardrails import scan_for_injection, scrub
from backend.app.repositories.repositories import TicketRepository
from backend.app.schemas.common import Category, Severity
from backend.app.schemas.workflow import (
    Classification,
    SeverityAssessment,
    TicketSummaryModel,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agents.state import SupportState, SupportUpdate

logger = logging.getLogger(__name__)

#: The node ids, spelled once. These are the ``completed_nodes`` values the
#: frontend renders as progress, so they must never be re-typed by hand.
NODE_UNDERSTAND_TICKET = "understand_ticket"
NODE_CLASSIFY_SEVERITY = "classify_severity"
NODE_TICKET_SUMMARY = "ticket_summary"

#: Ticket text is read once per run and never stored back into state.  The
#: checkpoint travels to disk after every node, so keeping the raw body in state
#: would re-write the customer's message six times over.
TEXT_KEYS: tuple[str, ...] = ("body", "subject", "text")


def ticket_text(state: SupportState) -> str:
    """The ticket text this node reads — ``subject`` then ``body``.

    Reads the keys the graph seeded (P10-5 puts ``subject`` and ``body`` into
    the state from the ``Ticket`` row) and tolerates their absence: an empty
    ticket is a real case, and the deterministic rules answer it with
    ``Category.OTHER`` rather than raising.
    """
    parts: list[str] = []
    for key in TEXT_KEYS:
        value = state.get(key)  # type: ignore[call-overload]
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return "\n".join(parts)


def _done(node_id: str, node: str) -> dict[str, Any]:
    """The two reducer keys every completed node must claim."""
    return {"completed_nodes": [node_id], "current_node": node}


async def understand_ticket(state: SupportState) -> SupportUpdate:
    """Classify the ticket into one of 10 categories with a one-line summary (F2).

    Reads ``body``/``subject`` from the state, asks the Supervisor for a
    ``Classification``, and records the injection scan (N4) as an *advisory*
    signal: the matched pattern names are stored, never the ticket text that
    matched them.  ``assess_risk`` reads that flag later to raise the run's risk;
    nothing is blocked here.

    Returns:
        ``classification``, ``completed_nodes``, ``current_node`` — plus
        ``errors`` only when the injection scan itself failed.
    """
    node = NODE_UNDERSTAND_TICKET
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()
    text = ticket_text(state)

    classification = await SupportSupervisorAgent().understand_ticket(text)
    usage = _usage_of(classification)

    # N4: advisory only. A scan that cannot run is recorded, never fatal — the
    # pattern table is deterministic, so the only way it fails is a bug, and a
    # missing signal must not cost the customer their ticket.
    errors: list[str] = []
    try:
        scan = scan_for_injection(text)
    except Exception as exc:  # noqa: BLE001 - a guardrail failure is data, not a crash
        logger.warning("injection scan failed", extra={"node": node, "error": str(exc)})
        scan = None
        errors.append(f"injection scan failed: {type(exc).__name__}")

    await record_llm(
        tracer, node, usage, (time.perf_counter() - started) * 1000, "classification"
    )
    await tracer.completed(node)
    logger.info(
        "understand_ticket completed",
        extra={
            "node": node,
            "category": classification.category,
            "confidence": classification.confidence,
            "injection_flagged": bool(scan and scan.flagged),
        },
    )
    return {
        "classification": classification,
        "injection_flagged": bool(scan and scan.flagged),
        "injection_patterns": list(scan.patterns) if scan else [],
        "token_usage": usage,
        "errors": errors,
        **_done(node, node),
    }


async def classify_severity(state: SupportState) -> SupportUpdate:
    """Assess severity with its reason, keeping the F2 category (F3).

    The category is **carried forward**, not re-derived: a ticket has one
    category, and re-classifying it here would let the second pass disagree with
    the first — which would make the retrieval query, the escalation rules and
    the summary all answer to a different answer than the one the run already
    committed to.

    Returns:
        ``severity``, ``completed_nodes``, ``current_node``.
    """
    node = NODE_CLASSIFY_SEVERITY
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()
    text = ticket_text(state)

    assessment = await SupportSupervisorAgent().assess_severity(text)
    usage = _usage_of(assessment)
    classification = state.get("classification")

    await record_llm(
        tracer, node, usage, (time.perf_counter() - started) * 1000, "severity"
    )
    await tracer.completed(node)
    logger.info(
        "classify_severity completed",
        extra={"node": node, "severity": assessment.severity},
    )
    update: SupportUpdate = {
        "severity": assessment,
        "token_usage": usage,
        **_done(node, node),
    }
    # Carry the F2 answer forward rather than recomputing it: a ticket has one
    # category, and a second classification could disagree with the first.
    if classification is not None:
        update["classification"] = Classification(
            category=classification.category,
            summary=classification.summary,
            confidence=classification.confidence,
            keywords=list(classification.keywords),
        )
    return update


async def ticket_summary(state: SupportState) -> SupportUpdate:
    """Write the durable summary to the ticket and hold it in state (F11).

    Runs at the **end** of every route — low risk, escalated, and resumed after
    an approval — because F11 requires a summary after *every* run, not only
    after a resolved one.

    The specialist needs a ``Classification`` and a ``SeverityAssessment``, so a
    state that reached this node without them (a graph entered mid-route, or a
    run whose earlier node failed) is answered with a deterministic default
    rather than an exception: the summary is a concatenation of the two answers,
    and ``OTHER``/``low`` is the honest answer for a ticket nothing classified.

    The write is guarded: a repository failure is appended to ``errors`` and the
    node still returns the summary, so the run completes and the summary survives
    in ``workflow_runs.state``.  Losing a whole run to save one row would trade a
    recoverable problem for an unrecoverable one.

    Returns:
        ``summary``, ``classification``, ``severity``, ``token_usage``, and
        ``errors`` when the ticket could not be updated.
    """
    node = NODE_TICKET_SUMMARY
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    classification = _classification(state)
    severity = _severity(state)
    summary = await SupportSupervisorAgent().ticket_summary(classification, severity)

    errors: list[str] = []
    ticket_id = state.get("ticket_id", "")
    if ticket_id:
        try:
            ok, reason = await _persist_summary(
                ticket_id, summary, classification, severity
            )
            if not ok:
                errors.append(f"ticket summary not persisted: {reason}")
        except Exception as exc:  # noqa: BLE001 - persistence failure is data, not a crash
            errors.append(f"ticket summary not persisted: {type(exc).__name__}: {exc}")
    else:
        errors.append("ticket summary not persisted: no ticket id in state")

    # ticket_summary is deterministic (no model call), so the LLM record stays
    # empty of usage rather than charging a call that never happened.
    await record_llm(
        tracer, node, {}, (time.perf_counter() - started) * 1000, "summary"
    )
    await tracer.completed(node)
    logger.info(
        "ticket_summary completed",
        extra={"node": node, "persisted": not errors, "tags": len(summary.tags)},
    )
    return {
        "summary": summary,
        # The ticket row carries the human-readable facts; the state keeps the
        # models the rest of the run reads, so a resumed graph sees the same
        # answers this node wrote.
        "classification": classification,
        "severity": severity,
        "errors": errors,
        "token_usage": {},
        **_done(node, node),
    }


def _classification(state: SupportState) -> Classification:
    """The F2 answer from state, or a deterministic ``OTHER`` default.

    ``SupportState`` is ``total=False``, so ``classification`` is *absent* before
    ``understand_ticket`` runs.  Falling back here keeps ``ticket_summary`` total
    for every route into it; the summary is then tagged ``other`` rather than the
    run failing.
    """
    found = state.get("classification")
    if found is not None:
        return found
    return Classification(
        category=Category.OTHER,
        summary="No ticket text supplied.",
        confidence=0.0,
    )


def _severity(state: SupportState) -> SeverityAssessment:
    """The F3 answer from state, or the low default with its reason."""
    found = state.get("severity")
    if found is not None:
        return found
    return SeverityAssessment(
        severity=Severity.LOW,
        reason="no severity assessment was recorded before the summary node",
    )


async def _persist_summary(
    ticket_id: str,
    summary: TicketSummaryModel,
    classification: Classification | None,
    severity: SeverityAssessment | None,
) -> tuple[bool, str]:
    """Write the summary and triage onto the ticket row. Returns ``(ok, reason)``.

    One defence before the string reaches a customer-visible row: ``scrub()``
    (N7) — a customer who pasted an API key or a card number into the ticket
    must not have it copied onto the ticket's own summary.

    The repositories are **synchronous** and the session is sync SQLAlchemy, so
    the write runs on a worker thread (``run_in_threadpool``) over
    :func:`~backend.app.core.database.get_sync_engine` — the same pattern the
    ticket routes use.  Doing it on the event loop would raise
    ``MissingGreenlet`` inside an ``async def`` node.

    Never raises: any failure becomes ``(False, reason)``.
    """
    cleaned = scrub(summary.summary)
    fields: dict[str, Any] = {"summary": cleaned.text}
    # Write the triage alongside the text, so a reader of the ticket row alone
    # sees the same category and severity the graph produced.
    if classification is not None:
        fields["category"] = classification.category
    if severity is not None:
        fields["severity"] = severity.severity
        fields["severity_reason"] = severity.reason
    try:
        await run_in_threadpool(_write_ticket_fields, ticket_id, fields)
    except Exception as exc:  # noqa: BLE001 - a write failure must not fail the run
        logger.warning(
            "ticket summary write failed",
            extra={"ticket_id": ticket_id, "error": str(exc)},
        )
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def _write_ticket_fields(ticket_id: str, fields: dict[str, Any]) -> None:
    """The sync half of the write, run in a worker thread.

    ``BaseRepository.update`` raises ``ValueError`` when the row is absent; that
    is rolled back and re-raised so the node turns it into an ``errors`` entry
    rather than a failed run.  This never runs on the event loop.
    """
    with Session(get_sync_engine()) as session:
        try:
            TicketRepository(session).update(ticket_id, **fields)
        except ValueError:
            session.rollback()
            raise
        session.commit()


def _usage_of(model: Any) -> dict[str, Any]:
    """The usage counters attached to a specialist's answer, if any.

    The fake provider costs nothing (F14), so an offline run reports zeros and
    the cost metrics stay honest rather than guessing at a price.
    """
    raw = getattr(model, "token_usage", None)
    return raw if isinstance(raw, dict) else {}


__all__ = [
    "NODE_CLASSIFY_SEVERITY",
    "NODE_TICKET_SUMMARY",
    "NODE_UNDERSTAND_TICKET",
    "TEXT_KEYS",
    "classify_severity",
    "ticket_summary",
    "ticket_text",
    "understand_ticket",
]