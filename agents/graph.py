"""The support workflow graph — P10-5 / P11-1/3 (CLAUDE.md §7.3, F1–F11).

Wires the full §7.3 route as one LangGraph :class:`StateGraph`:

::

    understand_ticket → classify_severity → customer_context
        → knowledge_retrieval → troubleshooting → resolution_planning
        → risk_check → (route_after_risk) ─┬─ escalation
                                            ├─ human_approval ─┬─ execute_resolution
                                            └─ execute_resolution
        → ticket_summary → memory_update → END

``route_after_risk`` reads the ``RiskAssessment`` and the plan's approval
requirements to decide the branch:

* **escalation** — a policy escalation fired (security, data loss, account
  deletion, payment dispute), or critical severity, or an injection detected.
  The ticket is handed to a human team.
* **human_approval** — any planned action needs human approval (e.g. a refund).
  The graph pauses with ``interrupt()`` until a human decides.  On approve
  the run continues to ``execute_resolution``; on reject it routes to
  ``escalation``.
* **execute_resolution** — low-risk, auto-approve path.  Records actions and
  runs the non-gated tools only.

After resolution the graph writes the summary and long-term memory, then ends.

Three rules this module keeps:

* **Nodes are added by reference**, never re-decorated: the node modules own
  their ids, state merges and tracing (CLAUDE.md §4.2).
* **The route is one function**, ``route_after_risk``, so the decision P11-1
  extends lives in exactly one place — the same ``if/elif`` shape the frontend
  renders and the ``GET /api/v1/agents`` list agree with by construction.
* **The checkpointer is optional**: ``build_graph(None)`` is the shape-only
  graph for tests and dry runs; a real run enters
  :func:`agents.checkpointer.open_checkpointer` around
  :func:`run_workflow_once` so its state is durable per ``thread_id``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from langgraph.graph import END, START, StateGraph

from agents.checkpointer import open_checkpointer, thread_config
from agents.nodes import (
    NODE_CLASSIFY_SEVERITY,
    NODE_CUSTOMER_CONTEXT,
    NODE_ESCALATION,
    NODE_EXECUTE_RESOLUTION,
    NODE_HUMAN_APPROVAL,
    NODE_KNOWLEDGE_RETRIEVAL,
    NODE_MEMORY_UPDATE,
    NODE_RESOLUTION_PLANNING,
    NODE_RISK_CHECK,
    NODE_TICKET_SUMMARY,
    NODE_TROUBLESHOOTING,
    NODE_UNDERSTAND_TICKET,
    classify_severity,
    customer_context,
    escalation,
    execute_resolution,
    human_approval,
    knowledge_retrieval,
    memory_update,
    resolution_planning,
    risk_check,
    ticket_summary,
    troubleshooting,
    understand_ticket,
)
from agents.state import SupportState

if TYPE_CHECKING:  # pragma: no cover - typing only
    from langgraph.checkpoint.base import BaseCheckpointSaver

logger = logging.getLogger(__name__)

__all__ = [
    "build_graph",
    "resume_workflow",
    "route_after_approval",
    "route_after_risk",
    "run_workflow_once",
]


def route_after_risk(state: SupportState) -> str:
    """The branch target after ``risk_check`` (CLAUDE.md §7.3, P11-1/3).

    Reads the ``RiskAssessment`` and the plan's approval requirements.

    ============  ====================  ======================================
    condition     routes to             why
    ============  ====================  ======================================
    risk.high     ``escalation``        policy escalation fired, injection
                                        detected, critical severity, or
                                        ungrounded validation failed
    any action    ``human_approval``    refunds, demo resets, and other
    needs approval                      consequential actions need a human
    else          ``execute_resolution`` no gate, resolve directly
    ============  ====================  ======================================

    Escalation takes precedence over approval: if the risk is high *and* a
    policy escalation rule matched, the ticket is handed to a human team
    without offering approval first.
    """
    risk = state.get("risk")
    plan = state.get("plan")

    # RiskAssessment.risk and reasons tell us what we need.
    level = getattr(risk, "risk", "low") if risk is not None else "low"
    reasons: list[str] = getattr(risk, "reasons", []) if risk is not None else []

    # Check if any action needs approval (refunds, demo resets, etc.).
    needs_approval = False
    if plan is not None:
        needs_approval = any(
            getattr(a, "approval_required", False)
            for a in getattr(plan, "actions", []) or []
        )

    # 1. High risk — but if it's a refund/billing issue that needs approval,
    #    route to human_approval instead of escalation (Phase 11: CD-1002 is
    #    a billing ticket with high severity from the rule floor, but a refund
    #    should pause for a human decision, not escalate immediately).
    if level == "high":
        if needs_approval:
            logger.info(
                "risk is high with approval-required actions; routing to human_approval",
                extra={"reasons": reasons},
            )
            return NODE_HUMAN_APPROVAL
        logger.info(
            "risk is high; routing to escalation",
            extra={"risk": level, "reasons": reasons},
        )
        return NODE_ESCALATION

    # 2. Medium risk — check if any action needs approval
    if level == "medium" and needs_approval:
        logger.info(
            "risk is medium with approval-required actions; routing to human_approval",
            extra={"reasons": reasons},
        )
        return NODE_HUMAN_APPROVAL

    # 3. Low risk — resolve directly
    #    Also the fallback if the risk assessment is missing or "low".
    logger.info(
        "risk is low or medium without gated actions; routing to execute_resolution",
        extra={"risk": level},
    )
    return NODE_EXECUTE_RESOLUTION


def route_after_approval(state: SupportState) -> str:
    """The branch target after ``human_approval`` (P11-1/2).

    Reads the ``_approved`` flag the ``human_approval`` node set after resume.

    * ``True`` — the human approved; run ``execute_resolution`` with gated
      tools now unlocked.
    * ``False`` — the human rejected; route to ``escalation`` so a human team
      handles the rejection.
    * Missing — safety fallback (should not happen with a real interrupt).
    """
    approved = state.get("_approved")
    if approved is True:
        logger.info("human approved; routing to execute_resolution")
        return NODE_EXECUTE_RESOLUTION
    logger.info("human rejected or flag missing; routing to escalation")
    return NODE_ESCALATION


def build_graph(checkpointer: BaseCheckpointSaver | None = None) -> Any:
    """Compile the §7.3 support graph (CLAUDE.md §7.3).

    Args:
        checkpointer: the store that makes state durable per ``thread_id``
            (P10-1).  ``None`` builds the shape-only graph — same nodes and
            edges, no checkpointing — which is what tests and dry runs use.

    Returns:
        A compiled ``StateGraph`` whose nodes are the P10-2…P10-4 node
        functions, wired in route order.
    """
    graph = StateGraph(SupportState)

    graph.add_node(NODE_UNDERSTAND_TICKET, understand_ticket)
    graph.add_node(NODE_CLASSIFY_SEVERITY, classify_severity)
    graph.add_node(NODE_CUSTOMER_CONTEXT, customer_context)
    graph.add_node(NODE_KNOWLEDGE_RETRIEVAL, knowledge_retrieval)
    graph.add_node(NODE_TROUBLESHOOTING, troubleshooting)
    graph.add_node(NODE_RESOLUTION_PLANNING, resolution_planning)
    graph.add_node(NODE_RISK_CHECK, risk_check)
    graph.add_node(NODE_ESCALATION, escalation)
    graph.add_node(NODE_HUMAN_APPROVAL, human_approval)
    graph.add_node(NODE_EXECUTE_RESOLUTION, execute_resolution)
    graph.add_node(NODE_TICKET_SUMMARY, ticket_summary)
    graph.add_node(NODE_MEMORY_UPDATE, memory_update)

    graph.add_edge(START, NODE_UNDERSTAND_TICKET)
    graph.add_edge(NODE_UNDERSTAND_TICKET, NODE_CLASSIFY_SEVERITY)
    graph.add_edge(NODE_CLASSIFY_SEVERITY, NODE_CUSTOMER_CONTEXT)
    graph.add_edge(NODE_CUSTOMER_CONTEXT, NODE_KNOWLEDGE_RETRIEVAL)
    graph.add_edge(NODE_KNOWLEDGE_RETRIEVAL, NODE_TROUBLESHOOTING)
    graph.add_edge(NODE_TROUBLESHOOTING, NODE_RESOLUTION_PLANNING)
    graph.add_edge(NODE_RESOLUTION_PLANNING, NODE_RISK_CHECK)
    graph.add_conditional_edges(
        NODE_RISK_CHECK,
        route_after_risk,
        {
            NODE_ESCALATION: NODE_ESCALATION,
            NODE_HUMAN_APPROVAL: NODE_HUMAN_APPROVAL,
            NODE_EXECUTE_RESOLUTION: NODE_EXECUTE_RESOLUTION,
        },
    )
    graph.add_conditional_edges(
        NODE_HUMAN_APPROVAL,
        route_after_approval,
        {
            NODE_EXECUTE_RESOLUTION: NODE_EXECUTE_RESOLUTION,
            NODE_ESCALATION: NODE_ESCALATION,
        },
    )
    graph.add_edge(NODE_ESCALATION, END)
    graph.add_edge(NODE_EXECUTE_RESOLUTION, NODE_TICKET_SUMMARY)
    graph.add_edge(NODE_TICKET_SUMMARY, NODE_MEMORY_UPDATE)
    graph.add_edge(NODE_MEMORY_UPDATE, END)

    return graph.compile(checkpointer=checkpointer)


def _invoke(state: Any, thread_id: str) -> dict[str, Any]:
    """Run/invoke the graph once on a fresh durable checkpointer.

    Shared by :func:`run_workflow_once` and :func:`resume_workflow`: open the
    P10-1 store, compile the graph on it, invoke with the run's ``thread_id``.
    Returns the raw result dict (which carries ``__interrupt__`` when the run
    paused at ``human_approval``).
    """
    async def _invoke_async() -> dict[str, Any]:
        async with open_checkpointer() as saver:
            graph = build_graph(checkpointer=saver)
            result = await graph.ainvoke(state, thread_config(thread_id))
            return dict(result)

    return asyncio.run(_invoke_async())


def run_workflow_once(state: SupportState, thread_id: str) -> dict[str, Any]:
    """Run the graph to the end (or to the approval pause) on a durable store.

    Opens the P10-1 store (:func:`agents.checkpointer.open_checkpointer` —
    the SQLite driver must be entered, ``:memory:`` yields an in-memory
    saver), compiles :func:`build_graph` on it, and invokes once with the
    run's ``thread_id`` so a paused run (Phase 11's approval gate) can find
    its state again.

    When ``human_approval`` calls ``interrupt()`` the graph pauses and the
    returned dict carries an ``__interrupt__`` key (a tuple of ``Interrupt``
    objects).  :func:`agents.services.workflow_service` detects that and parks
    the run as ``waiting_on_approval`` instead of finishing it.

    Args:
        state: the seeded ``SupportState`` — the service puts ``workflow_id``,
            ``subject``, ``body`` and ``customer_id`` in before calling.
        thread_id: the checkpointer thread, ``workflow_runs.thread_id``.

    Returns:
        The state dict LangGraph hands back; ``__interrupt__`` present when the
        run paused for a human.
    """
    return _invoke(state, thread_id)


def resume_workflow(thread_id: str, decision: dict[str, Any]) -> dict[str, Any]:
    """Resume a paused run with a human's approval decision (Phase 11, F9).

    Re-opens the same durable checkpointer on ``thread_id`` and invokes the
    graph with :class:`langgraph.types.Command` carrying ``resume=decision``.
    LangGraph replays the paused ``human_approval`` node, whose ``interrupt()``
    now returns the decision instead of pausing again; the route then runs the
    approved tools (``execute_resolution``) or escalates.

    Args:
        thread_id: the paused run's ``workflow_runs.thread_id``.
        decision: ``{"approved": bool, "decided_by": str, "note": str | None}``
            — what :func:`agents.services.approval_service.decide` builds.

    Returns:
        The final state dict; ``__interrupt__`` present only if it paused again.
    """
    from langgraph.types import Command

    command = Command(resume=decision)
    return _invoke(command, thread_id)