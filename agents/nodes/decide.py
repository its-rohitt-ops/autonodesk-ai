"""Escalation, approval, and memory graph nodes — P11-1 (CLAUDE.md §7.3, F9/F10/F11).

Three nodes, in the order the route runs them after ``risk_check``:

================================  =====================================  =====
node                              what it writes back                    F
================================  =====================================  =====
``escalation``                    ``escalations`` row + ticket status    F10
``human_approval``                ``approval_requests`` row +            F9
                                  LangGraph ``interrupt()``
``memory_update``                 ``customer_memory`` rows               F11
================================  =====================================  =====

Same contract as :mod:`agents.nodes.resolution`: read the state, write to the
database, trace, return a **partial** dict.  Rules specific to this stage:

* **``escalation`` is the third branch** after ``risk_check`` — a policy
  escalation (security, data loss, account deletion, payment dispute) or a
  rejected approval lands here and writes an ``escalations`` row plus sets
  ``ticket.status = "escalated"``.  The node is idempotent: if the ticket is
  already escalated it does nothing.
* **``human_approval`` pauses for a human.**  It records one
  ``approval_requests`` row per planned action whose ``approval_required`` flag
  is ``True`` (keyed by ticket + run, since the ``resolution_actions`` rows are
  written by ``execute_resolution`` *after* the gate), then calls
  :func:`langgraph.types.interrupt` with the ``approval_requests`` ids so the
  service can pause and the UI can show the pending gate.  A resume
  (``Command(resume=…)``) reads the decision, marks the requests, and sets the
  ``_approved`` flag the router reads: approve → ``execute_resolution`` (which
  now runs the gated tools with ``approved=True``), reject → ``escalation``.
* **``memory_update`` is idempotent** by ticket: a note with the same kind and
  ticket already on the customer is not written twice, so a resumed run does
  not duplicate the F11 memory.
* **No node raises.**  A database write failure is an ``errors`` entry and the
  route continues — the run is marked ``error`` by the service, not here.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from langgraph.types import interrupt

from agents.nodes.tracing import record_llm, tracer_for
from backend.app.schemas.common import MemoryNoteKind, TicketStatus

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agents.state import SupportState, SupportUpdate

logger = logging.getLogger(__name__)

#: The node ids, spelled once — the ``completed_nodes`` values the frontend
#: renders as progress (same rule as :mod:`agents.nodes.supervisor`).
NODE_ESCALATION = "escalation"
NODE_HUMAN_APPROVAL = "human_approval"
NODE_MEMORY_UPDATE = "memory_update"


def _done(node_id: str) -> dict[str, Any]:
    """The two reducer keys every completed node must claim."""
    return {"completed_nodes": [node_id], "current_node": node_id}


def _session_factory():
    """A short-lived sync session for the few DB writes these nodes do."""
    from sqlalchemy.orm import Session

    from backend.app.core.database import get_sync_engine

    return Session(get_sync_engine())


def _ticket_id(state: SupportState) -> str:
    """The ticket id, or ``""`` — never raises on a missing key."""
    value = state.get("ticket_id")  # type: ignore[call-overload]
    return value.strip() if isinstance(value, str) else ""


def _customer_id(state: SupportState) -> str | None:
    """The customer id, or ``None`` — never raises on a missing key."""
    value = state.get("customer_id")
    return value.strip() if isinstance(value, str) else None


# ── Escalation node ──────────────────────────────────────────────────────────


async def escalation(state: SupportState) -> SupportUpdate:
    """Escalate the ticket to the named human team (F10).

    Reads the ``risk`` assessment and the optional ``escalation`` typed slice
    (the Escalation Agent already decided which team); writes an ``escalations``
    row and sets ``ticket.status = "escalated"``.  A ticket that is already
    escalated is left untouched — the node is idempotent.

    Returns:
        ``completed_nodes``, ``current_node``, and ``errors`` on a write failure.
    """
    node = NODE_ESCALATION
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    ticket_id = _ticket_id(state)
    errors: list[str] = []

    risk = state.get("risk")
    escalation_model = state.get("escalation")

    team: str = "support-escalations"
    reason: str = "Policy escalation"
    if escalation_model is not None:
        if escalation_model.team:
            team = str(escalation_model.team)
        if escalation_model.reason:
            reason = escalation_model.reason
    elif risk is not None and risk.reasons:
        reason = risk.reasons[0]

    if ticket_id:
        try:
            from backend.app.repositories.repositories import (
                EscalationRepository,
                TicketRepository,
            )

            with _session_factory() as session:
                ticket_repo = TicketRepository(session)
                ticket = ticket_repo.get(ticket_id)
                already = (
                    ticket is not None
                    and ticket.status == TicketStatus.ESCALATED
                )
                if not already:
                    esca_repo = EscalationRepository(session)
                    esca_repo.create(
                        ticket_id=ticket_id,
                        run_id=state.get("workflow_id"),
                        team=team,
                        reason=reason,
                        status="open",
                    )
                    ticket_repo.update_status(ticket_id, TicketStatus.ESCALATED)
                    session.commit()
                    logger.info(
                        "ticket escalated",
                        extra={"ticket_id": ticket_id, "team": team, "reason": reason},
                    )
        except Exception as exc:  # noqa: BLE001 - a write failure is data, not a crash
            logger.warning(
                "could not write escalation row",
                extra={"node": node, "ticket_id": ticket_id, "error": str(exc)},
            )
            errors.append(f"escalation write failed: {exc}")

    await record_llm(tracer, node, {}, (time.perf_counter() - started) * 1000, "escalation")
    await tracer.completed(node)

    update: SupportUpdate = {**_done(node)}
    if errors:
        update["errors"] = errors
    return update


# ── Human approval node ──────────────────────────────────────────────────────


async def human_approval(state: SupportState) -> SupportUpdate:
    """Pause the graph for a human to approve or reject a consequential action (F9).

    Two stages:

    1. **Record approval requests** — one ``approval_requests`` row per planned
       action whose ``approval_required`` is ``True``.  The ``resolution_actions``
       rows are written by ``execute_resolution`` *after* the gate, so these
       requests are keyed by ticket + run rather than by an action id.  A run
       that already has pending requests (re-entered from a checkpoint) does not
       duplicate them.
    2. **Interrupt** — calls :func:`langgraph.types.interrupt` with the
       ``approval_requests`` ids so the service can store the thread and the UI
       can show the pending gate.  On resume the call returns the
       ``Command(resume=…)`` payload; this node marks the requests decided and
       returns ``_approved`` for :func:`agents.graph.route_after_approval`.

    This node never grants approval itself — it only records the gate and reads
    the human's decision.

    Returns:
        ``_approved`` (bool), ``completed_nodes``, ``current_node``, and
        ``errors`` on a write failure.  Does not return until the interrupt is
        resumed.
    """
    node = NODE_HUMAN_APPROVAL
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    ticket_id = _ticket_id(state)
    plan = state.get("plan")
    errors: list[str] = []

    gated = [
        a for a in (list(plan.actions) if plan is not None else [])
        if a.approval_required
    ]

    request_ids: list[str] = []
    if ticket_id and gated:
        try:
            from backend.app.repositories.repositories import (
                ApprovalRequestRepository,
            )

            with _session_factory() as session:
                ar_repo = ApprovalRequestRepository(session)
                pending = [
                    r for r in ar_repo.list_by_ticket(ticket_id)
                    if r.status == "pending"
                ]
                if pending:
                    request_ids = [str(r.id) for r in pending]
                else:
                    for action in gated:
                        row = ar_repo.create(
                            ticket_id=ticket_id,
                            run_id=state.get("workflow_id"),
                            reason=action.detail or f"Approval required for {action.kind}",
                            status="pending",
                        )
                        request_ids.append(str(row.id))
                    session.commit()
        except Exception as exc:  # noqa: BLE001 - a write failure is data, not a crash
            logger.warning(
                "could not record approval requests",
                extra={"node": node, "ticket_id": ticket_id, "error": str(exc)},
            )
            errors.append(f"approval request write failed: {exc}")

    await record_llm(tracer, node, {}, (time.perf_counter() - started) * 1000, "human_approval")
    await tracer.completed(node)

    if errors:
        return {**_done(node), "_approved": False, "errors": errors}

    # Interrupt — pause until a human decides.  The payload lists the request ids
    # the UI shows; the resume value is the decision the service writes.
    payload = {
        "node": node,
        "ticket_id": ticket_id,
        "approval_request_ids": request_ids,
    }
    resume = interrupt(payload)

    decision = resume if isinstance(resume, dict) else {}
    approved = bool(decision.get("approved", False))
    decided_by = str(decision.get("decided_by") or "system")
    note = decision.get("note")

    if ticket_id and request_ids:
        try:
            from backend.app.repositories.repositories import (
                ApprovalRequestRepository,
            )

            with _session_factory() as session:
                ar_repo = ApprovalRequestRepository(session)
                for rid in request_ids:
                    row = ar_repo.get(rid)
                    if row is None or row.status != "pending":
                        continue
                    if approved:
                        ar_repo.approve(rid, decided_by, note)
                    else:
                        ar_repo.reject(rid, decided_by, note)
                session.commit()
        except Exception as exc:  # noqa: BLE001 - a write failure is data, not a crash
            logger.warning(
                "could not update approval requests after resume",
                extra={"node": node, "ticket_id": ticket_id, "error": str(exc)},
            )
            errors.append(f"approval update after resume failed: {exc}")

    update: SupportUpdate = {**_done(node), "_approved": approved}
    if errors:
        update["errors"] = errors
    return update


# ── Memory update node ───────────────────────────────────────────────────────


async def memory_update(state: SupportState) -> SupportUpdate:
    """Record the resolution as long-term customer memory (F11).

    Reads the completed state slices (``classification``, ``diagnosis``, ``plan``)
    and writes scrubbed, deduplicated notes to ``customer_memory``.  Dedup is by
    ``(customer, kind, ticket)`` — a note of the same kind for the same ticket is
    not written twice, so a resumed run does not duplicate the F11 memory.

    No secrets are written (N7): the node stores the structured, scrubbed slices
    the earlier nodes already produced, never raw ticket bodies or credentials.

    Returns:
        ``completed_nodes``, ``current_node``, and ``errors`` on a write failure.
    """
    node = NODE_MEMORY_UPDATE
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    ticket_id = _ticket_id(state)
    customer_id = _customer_id(state)
    errors: list[str] = []

    if ticket_id and customer_id:
        try:
            from backend.app.repositories.repositories import CustomerMemoryRepository

            with _session_factory() as session:
                mem_repo = CustomerMemoryRepository(session)
                existing = mem_repo.list_by_customer(customer_id, limit=50)
                seen = {(str(r.kind), r.ticket_id) for r in existing if r.ticket_id}

                notes: list[tuple[MemoryNoteKind, str]] = []

                classification = state.get("classification")
                if classification is not None and getattr(classification, "summary", None):
                    notes.append((MemoryNoteKind.PAST_ISSUE, classification.summary))

                diagnosis = state.get("diagnosis")
                if diagnosis is not None:
                    steps = list(getattr(diagnosis, "steps", []) or [])
                    if steps:
                        notes.append(
                            (MemoryNoteKind.TROUBLESHOOTING, ". ".join(str(s) for s in steps[:3]))
                        )

                plan = state.get("plan")
                if plan is not None and getattr(plan, "summary", None):
                    notes.append((MemoryNoteKind.NOTE, plan.summary))

                written = 0
                for kind, content in notes:
                    if (kind.value, ticket_id) in seen:
                        continue
                    mem_repo.create(
                        customer_id=customer_id,
                        kind=kind,
                        content=content,
                        ticket_id=ticket_id,
                    )
                    seen.add((kind.value, ticket_id))
                    written += 1
                session.commit()
                logger.info(
                    "memory updated",
                    extra={
                        "customer_id": customer_id,
                        "written": written,
                        "ticket_id": ticket_id,
                    },
                )
        except Exception as exc:  # noqa: BLE001 - a write failure is data, not a crash
            logger.warning(
                "could not write customer memory",
                extra={"node": node, "ticket_id": ticket_id, "error": str(exc)},
            )
            errors.append(f"memory write failed: {exc}")

    await record_llm(tracer, node, {}, (time.perf_counter() - started) * 1000, "memory")
    await tracer.completed(node)

    update: SupportUpdate = {**_done(node)}
    if errors:
        update["errors"] = errors
    return update


__all__ = [
    "NODE_ESCALATION",
    "NODE_HUMAN_APPROVAL",
    "NODE_MEMORY_UPDATE",
    "escalation",
    "human_approval",
    "memory_update",
]