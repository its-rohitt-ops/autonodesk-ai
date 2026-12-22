"""Investigate graph nodes — P10-3 (CLAUDE.md §7.3; F4/F5/F6/F7).

Three nodes, one specialist each, in the order the route runs them:

========================  =======================================  ======
node                      what it writes back                      F
========================  =======================================  ======
``customer_context``      ``customer_context`` (typed slice)       F4
``knowledge_retrieval``   ``knowledge`` (typed slice)              F5/F6
``troubleshooting``       ``diagnosis`` (typed slice)              F7
========================  =======================================  ======

Same contract as :mod:`agents.nodes.supervisor`: read the state, ask the
specialist, trace, return a **partial** dict.  What is specific to this stage:

* **Every payload is a typed slice, never a reducer field.**  ``knowledge_retrieval``
  produces the largest output in the workflow (retrieved articles); putting it
  anywhere but the replaced-in-place ``knowledge`` slice would re-write the same
  documents to the checkpointer after every later node (CLAUDE.md §7.3).
* **The three nodes form a pipeline.**  ``knowledge_retrieval`` reads the
  ``classification`` the first two nodes committed; ``troubleshooting`` reads
  both ``customer_context`` and ``knowledge``.  A missing input is a degraded
  run — a blank query, an unclassified ticket, no customer record — answered
  with the honest default (``Category.OTHER``), never an exception.
* **Degradation is data, not a crash.**  A tool the registry refuses (approval
  gate) or a customer who is not in the database degrades the sections; the
  specialists already turn those into empty sections, so the nodes do not
  re-guard the same failure — a degraded ``KnowledgeFindings`` or
  ``found=False`` context is stored as-is and the route continues.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from agents.nodes.supervisor import ticket_text
from agents.nodes.tracing import record_llm, tracer_for
from agents.specialists.customer import CustomerAgent
from agents.specialists.knowledge import KnowledgeAgent
from agents.specialists.troubleshooting import TroubleshootingAgent
from backend.app.schemas.common import Category

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agents.state import SupportState, SupportUpdate

logger = logging.getLogger(__name__)

#: The node ids, spelled once — the ``completed_nodes`` values the frontend
#: renders as progress (same rule as :mod:`agents.nodes.supervisor`).
NODE_CUSTOMER_CONTEXT = "customer_context"
NODE_KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
NODE_TROUBLESHOOTING = "troubleshooting"


def _done(node_id: str, node: str) -> dict[str, Any]:
    """The two reducer keys every completed node must claim."""
    return {"completed_nodes": [node_id], "current_node": node}


def _usage_of(model: Any) -> dict[str, Any]:
    """The usage counters attached to a specialist's answer, if any.

    The investigate specialists are deterministic or fake-provider in DEMO
    mode (F14), so an offline run reports zeros and the cost metrics stay
    honest rather than guessing at a price.
    """
    raw = getattr(model, "token_usage", None)
    return raw if isinstance(raw, dict) else {}


async def customer_context(state: SupportState) -> SupportUpdate:
    """Load everything about *who* is asking (F4) into the ``customer_context`` slice.

    Reads ``customer_id`` from the state (the graph loads it with the ticket
    row), asks the Customer Agent for a ``CustomerContext``, and stores it as
    one typed slice.  A ticket whose customer id is missing or unknown is not a
    failed node: the specialist already returns ``found=False`` with empty
    sections, and the route continues — the classification still stands.

    Returns:
        ``customer_context``, ``completed_nodes``, ``current_node``.
    """
    node = NODE_CUSTOMER_CONTEXT
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    customer_id = str(state.get("customer_id") or "")
    # ``found=False`` (an unknown or missing customer id) is a degraded
    # context, not an error entry: the specialist answers it honestly and the
    # route continues, so the run loses nothing a human would act on here.
    context = await CustomerAgent().run(customer_id)
    usage = _usage_of(context)

    await record_llm(
        tracer, node, usage, (time.perf_counter() - started) * 1000, "customer_context"
    )
    await tracer.completed(node)
    logger.info(
        "customer_context completed",
        extra={"node": node, "found": context.found, "customer_id": customer_id},
    )
    return {
        "customer_context": context,
        "token_usage": usage,
        **_done(node, node),
    }


async def knowledge_retrieval(state: SupportState) -> SupportUpdate:
    """Retrieve cited KB evidence and similar resolved cases (F5/F6).

    Reads the ticket text and the F2 ``classification`` the earlier nodes
    committed, asks the Knowledge Agent for ``KnowledgeFindings``, and stores
    it as one typed slice — **never** in a reducer field: retrieved articles
    are the largest payload in the run and a reducer would copy them into the
    checkpoint after every subsequent node (CLAUDE.md §7.3).

    An absent classification degrades the category argument to ``None`` and
    lets the deterministic keyword path classify the retrieval text; it never
    re-derives or contradicts the F2 answer.

    Returns:
        ``knowledge``, ``completed_nodes``, ``current_node``.
    """
    node = NODE_KNOWLEDGE_RETRIEVAL
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    classification = state.get("classification")
    category = classification.category if classification is not None else None
    subject = _subject(state)

    findings = await KnowledgeAgent().run(
        ticket_text(state), subject=subject, category=category
    )
    usage = _usage_of(findings)

    await record_llm(
        tracer, node, usage, (time.perf_counter() - started) * 1000, "knowledge"
    )
    await tracer.completed(node)
    logger.info(
        "knowledge_retrieval completed",
        extra={
            "node": node,
            "evidence": len(findings.evidence),
            "similar_cases": len(findings.similar_cases),
        },
    )
    return {
        "knowledge": findings,
        "token_usage": usage,
        **_done(node, node),
    }


async def troubleshooting(state: SupportState) -> SupportUpdate:
    """Diagnose the ticket from context and evidence (F7) into ``diagnosis``.

    The last node of the investigate stage: it reads ``customer_context`` and
    ``knowledge`` from state when they are there (incident-aware causes and
    citable evidence) and diagnoses regardless when they are not — the
    playbook steps and the guarded model call inside the specialist carry the
    run alone (F14).

    An absent classification falls back to ``Category.OTHER``: the playbook
    for ``other`` still gives every run a next step, and guessing a category
    here would contradict the F2 answer the run already committed to.

    Returns:
        ``diagnosis``, ``completed_nodes``, ``current_node``.
    """
    node = NODE_TROUBLESHOOTING
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    classification = state.get("classification")
    category = classification.category if classification is not None else Category.OTHER

    diagnosis = await TroubleshootingAgent().run(
        _subject(state),
        _body(state),
        category=category,
        context=state.get("customer_context"),
        findings=state.get("knowledge"),
    )
    usage = _usage_of(diagnosis)

    await record_llm(
        tracer, node, usage, (time.perf_counter() - started) * 1000, "diagnosis"
    )
    await tracer.completed(node)
    logger.info(
        "troubleshooting completed",
        extra={
            "node": node,
            "causes": len(diagnosis.probable_causes),
            "steps": len(diagnosis.steps),
        },
    )
    return {
        "diagnosis": diagnosis,
        "token_usage": usage,
        **_done(node, node),
    }


def _subject(state: SupportState) -> str:
    """The ticket subject, or ``""`` — never raises on a missing key."""
    value = state.get("subject")  # type: ignore[call-overload]
    return value.strip() if isinstance(value, str) else ""


def _body(state: SupportState) -> str:
    """The ticket body, or ``""`` — never raises on a missing key."""
    value = state.get("body")  # type: ignore[call-overload]
    return value.strip() if isinstance(value, str) else ""


__all__ = [
    "NODE_CUSTOMER_CONTEXT",
    "NODE_KNOWLEDGE_RETRIEVAL",
    "NODE_TROUBLESHOOTING",
    "customer_context",
    "knowledge_retrieval",
    "troubleshooting",
]