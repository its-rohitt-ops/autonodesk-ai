"""Graph node layer — Phase 10 (CLAUDE.md §7.3).

A **node** is the thin, boring function the graph runs.  Each one does four
things and nothing else::

    async def understand_ticket(state: SupportState) -> SupportUpdate:
        ...                       # 1. read the state it needs
        result = await ...        # 2. ask a specialist (Phase 9) for a typed answer
        ...                       # 3. record what happened (P10-6 tracer, seam here)
        return {...}              # 4. return a PARTIAL dict — only keys it produced

The specialists stay pure functions of their arguments; the graph owns the
state.  A node is the boundary between the two, and it owns three things a
specialist must not:

* **the state merge** — what it writes back, and which of the three reducer
  keys (``errors``, ``completed_nodes``, ``token_usage``) it appends to;
* **the claim of completion** — ``completed_nodes`` is the frontend's progress
  bar, so only a node that actually finished may say it did;
* **the tracing** — ``node_started`` / ``node_completed``, tool and LLM
  records (F13), written through the P10-6 seam in :mod:`agents.nodes.tracing`
  so a tracer failure can never fail a run.

Every node file in this package covers one group of the §7.3 route:

=====================  ===========================================  =========
module                 nodes                                        sub-task
=====================  ===========================================  =========
:mod:`~agents.nodes.supervisor`  ``understand_ticket``,              P10-2
                        ``classify_severity``, ``ticket_summary``
:mod:`~agents.nodes.investigate` ``customer_context``,               P10-3
                        ``knowledge_retrieval``, ``troubleshooting``
:mod:`~agents.nodes.resolution`  ``resolution_planning``,            P10-4
                        ``risk_check``, ``execute_resolution``
:mod:`~agents.nodes.decide`      ``escalation``, ``human_approval``,  P11-1
                        ``memory_update``
=====================  ===========================================  =========

:func:`node_ids` declares every node id in the order the graph runs them.  It
is the single place that knows the route, so the ids the frontend renders and
the ``GET /api/v1/agents`` response agree with each other by construction.
"""

from __future__ import annotations

from agents.nodes.investigate import (
    NODE_CUSTOMER_CONTEXT,
    NODE_KNOWLEDGE_RETRIEVAL,
    NODE_TROUBLESHOOTING,
    customer_context,
    knowledge_retrieval,
    troubleshooting,
)
from agents.nodes.decide import (
    NODE_ESCALATION,
    NODE_HUMAN_APPROVAL,
    NODE_MEMORY_UPDATE,
    escalation,
    human_approval,
    memory_update,
)
from agents.nodes.resolution import (
    NODE_EXECUTE_RESOLUTION,
    NODE_RESOLUTION_PLANNING,
    NODE_RISK_CHECK,
    execute_resolution,
    resolution_planning,
    risk_check,
)
from agents.nodes.supervisor import (
    NODE_CLASSIFY_SEVERITY,
    NODE_TICKET_SUMMARY,
    NODE_UNDERSTAND_TICKET,
    classify_severity,
    ticket_summary,
    understand_ticket,
)

#: Every node id in the graph, in the order :mod:`CLAUDE.md` §7.3 routes them.
#:
#: P10-2 contributes the first two and the last: ``ticket_summary`` runs after
#: the risk branch (``execute_resolution → ticket_summary → memory_update → END``),
#: and the order here already reflects that.  P10-3 adds the three investigate
#: stops; P10-4 adds the three resolution stops (``escalation`` and
#: ``human_approval`` between them are P11-1).
GRAPH_NODES: tuple[str, ...] = (
    NODE_UNDERSTAND_TICKET,
    NODE_CLASSIFY_SEVERITY,
    NODE_CUSTOMER_CONTEXT,
    NODE_KNOWLEDGE_RETRIEVAL,
    NODE_TROUBLESHOOTING,
    NODE_RESOLUTION_PLANNING,
    NODE_RISK_CHECK,
    NODE_ESCALATION,
    NODE_HUMAN_APPROVAL,
    NODE_EXECUTE_RESOLUTION,
    NODE_TICKET_SUMMARY,
    NODE_MEMORY_UPDATE,
)

__all__ = [
    "GRAPH_NODES",
    "NODE_CLASSIFY_SEVERITY",
    "NODE_CUSTOMER_CONTEXT",
    "NODE_ESCALATION",
    "NODE_EXECUTE_RESOLUTION",
    "NODE_HUMAN_APPROVAL",
    "NODE_KNOWLEDGE_RETRIEVAL",
    "NODE_MEMORY_UPDATE",
    "NODE_RESOLUTION_PLANNING",
    "NODE_RISK_CHECK",
    "NODE_TICKET_SUMMARY",
    "NODE_TROUBLESHOOTING",
    "NODE_UNDERSTAND_TICKET",
    "classify_severity",
    "customer_context",
    "escalation",
    "execute_resolution",
    "human_approval",
    "knowledge_retrieval",
    "memory_update",
    "node_ids",
    "resolution_planning",
    "risk_check",
    "ticket_summary",
    "troubleshooting",
    "understand_ticket",
]


def node_ids() -> tuple[str, ...]:
    """The node ids in route order.

    A function rather than an alias of :data:`GRAPH_NODES` so a caller can never
    accidentally mutate the module constant.
    """
    return GRAPH_NODES