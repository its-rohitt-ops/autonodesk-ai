"""The support workflow graph — P10-5 (CLAUDE.md §7.3, F1–F11).

Wires the P10-2…P10-4 nodes into the §7.3 route as one LangGraph
:class:`StateGraph`:

::

    understand_ticket → classify_severity → customer_context
        → knowledge_retrieval → troubleshooting → resolution_planning
        → risk_check → (route_after_risk) → execute_resolution
        → ticket_summary → END

Two stops of the full §7.3 route are **Phase 11 (P11-1)** and not part of this
graph yet: ``escalation`` and ``human_approval`` between ``risk_check`` and
``execute_resolution``, and ``memory_update`` after ``ticket_summary``.  Until
they land, :func:`route_after_risk` reads the ``RiskAssessment`` but always
routes to ``execute_resolution`` — the risk score is recorded and traced, the
branch that acts on it comes with the approval gate.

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
    NODE_EXECUTE_RESOLUTION,
    NODE_KNOWLEDGE_RETRIEVAL,
    NODE_RESOLUTION_PLANNING,
    NODE_RISK_CHECK,
    NODE_TICKET_SUMMARY,
    NODE_TROUBLESHOOTING,
    NODE_UNDERSTAND_TICKET,
    classify_severity,
    customer_context,
    execute_resolution,
    knowledge_retrieval,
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
    "route_after_risk",
    "run_workflow_once",
]


def route_after_risk(state: SupportState) -> str:
    """The branch target after ``risk_check`` (CLAUDE.md §7.3, P11-1).

    Reads the ``RiskAssessment`` — high (approval needed, policy escalation
    fired, critical severity, injection, ungrounded reply) would route to
    ``human_approval`` / ``escalation``; otherwise the run resolves.  Those
    nodes are Phase 11, so **every** branch returns ``execute_resolution``
    today and the score is pure telemetry for now.  Keeping the decision in
    one named function is what P11-1 changes — nothing else.
    """
    risk = state.get("risk")
    level = getattr(risk, "risk", None)
    if level in ("high", "medium"):
        logger.info(
            "risk branch deferred to Phase 11; resolving anyway",
            extra={"risk": level, "reasons": getattr(risk, "reasons", [])},
        )
    return NODE_EXECUTE_RESOLUTION


def build_graph(checkpointer: "BaseCheckpointSaver | None" = None) -> Any:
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
    graph.add_node(NODE_EXECUTE_RESOLUTION, execute_resolution)
    graph.add_node(NODE_TICKET_SUMMARY, ticket_summary)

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
        {NODE_EXECUTE_RESOLUTION: NODE_EXECUTE_RESOLUTION},
    )
    graph.add_edge(NODE_EXECUTE_RESOLUTION, NODE_TICKET_SUMMARY)
    graph.add_edge(NODE_TICKET_SUMMARY, END)

    return graph.compile(checkpointer=checkpointer)


def run_workflow_once(state: SupportState, thread_id: str) -> dict[str, Any]:
    """Run the graph to the end on a durable checkpointer (P10-5).

    Opens the P10-1 store (:func:`agents.checkpointer.open_checkpointer` —
    the SQLite driver must be entered, ``:memory:`` yields an in-memory
    saver), compiles :func:`build_graph` on it, and invokes once with the
    run's ``thread_id`` so a resumed run (Phase 11's approval gate) can find
    its state again.

    Args:
        state: the seeded ``SupportState`` — the service puts ``workflow_id``,
            ``subject``, ``body`` and ``customer_id`` in before calling.
        thread_id: the checkpointer thread, ``workflow_runs.thread_id``.

    Returns:
        The final state dict LangGraph hands back.
    """
    async def _invoke() -> dict[str, Any]:
        async with open_checkpointer() as saver:
            graph = build_graph(checkpointer=saver)
            result = await graph.ainvoke(state, thread_config(thread_id))
            return dict(result)

    return asyncio.run(_invoke())