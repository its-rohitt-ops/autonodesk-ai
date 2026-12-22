"""Workflow state and its reducers — P10-1 (CLAUDE.md §7.3).

Every node in the graph returns a **partial** dict, never a whole state::

    async def troubleshooting(state: SupportState) -> SupportUpdate:
        ...
        return {"diagnosis": diagnosis, "token_usage": usage,
                "completed_nodes": [NODE], "current_node": NODE}

LangGraph merges those partial dicts into the state it carries between nodes.
Three of the keys need a **merge rule** instead of "overwrite", because more
than one node writes them and the value is cumulative:

===================  ==================  =========================================
key                  reducer             why
===================  ==================  =========================================
``errors``           :func:`merge_errors`   append, de-duplicated, order kept
``completed_nodes``  :func:`merge_nodes`    append, de-duplicated, order kept
``token_usage``      :func:`merge_usage`    sum every counter and the cost
===================  ==================  =========================================

Every other key is last-write-wins: a node that sets ``diagnosis`` replaces the
previous value, which is what "the current diagnosis" means.

Order is preserved on purpose.  ``completed_nodes`` is the list the UI renders
as progress (``GET /tickets/{id}/workflow``), and ``errors`` is read by a human
in the run trace.  Sorting either would hide the sequence of what happened, so
both reducers only append and drop exact repeats.

**Never put a large document into a reducer field.**  Reducer values are part of
the checkpoint and travel to the store after every node.  Retrieved articles,
raw ticket bodies and full prompts belong in their typed slices
(``KnowledgeFindings``, ``Diagnosis``, …), which a node overwrites in place.
"""

from __future__ import annotations

from typing import Annotated, Any, NotRequired, TypedDict

from backend.app.schemas.workflow import (
    AgentState,
    Classification,
    CustomerContext,
    Diagnosis,
    EscalationDecisionModel,
    KnowledgeFindings,
    ResolutionPlan,
    RiskAssessment,
    SeverityAssessment,
    TicketSummaryModel,
)

# ── Token accounting ───────────────────────────────────────────────────────

#: The four numbers ``docs/API_CONTRACT.md`` §3.9 reports as ``token_usage``.
USAGE_KEYS: tuple[str, ...] = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "estimated_cost_usd",
)

#: Every other counter a provider may report (cached prompts, reasoning
#: tokens, …).  Summed like :data:`USAGE_KEYS` but not part of the contract, so
#: they are kept separately rather than invented into the wire shape.
EXTRA_USAGE_KEYS: tuple[str, ...] = (
    "cache_read_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)

ZERO_USAGE: dict[str, float | int] = {
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "total_tokens": 0,
    "estimated_cost_usd": 0.0,
}


def empty_usage() -> dict[str, Any]:
    """A fresh zeroed usage dict — never share one instance between runs.

    The fake provider in ``backend/app/core/llm.py`` returns this shape, so an
    offline run reads ``total_tokens: 0`` and the cost metrics stay honest.
    """
    return {key: value for key, value in ZERO_USAGE.items()}


def normalise_usage(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Coerce one usage report into the canonical dict shape.

    Missing counters become ``0`` rather than ``None`` so a summed total is
    never poisoned by a provider that only reports two of the four numbers.
    Non-numeric values are dropped instead of raising mid-run: a bogus
    ``"free"`` for cost is a bad provider response, not a reason to lose the
    whole workflow state.
    """
    usage = empty_usage()
    for key in (*USAGE_KEYS, *EXTRA_USAGE_KEYS):
        if key not in (raw or {}):
            continue
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        usage[key] = value
    return usage


def merge_usage(
    left: dict[str, Any] | None, right: dict[str, Any] | None
) -> dict[str, Any]:
    """Sum two usage reports (LangGraph reducer for ``token_usage``).

    ``total_tokens`` is recomputed from the parts when both reports omit it, so
    a provider that reports ``prompt``/``completion`` only still yields a correct
    total.  An explicitly reported total is trusted over the computed one.
    """
    merged = normalise_usage(left)
    for key, value in normalise_usage(right).items():
        merged[key] = float(merged.get(key, 0)) + float(value)  # type: ignore[call-overload]
    if merged["prompt_tokens"] + merged["completion_tokens"] > 0:
        merged["total_tokens"] = max(
            int(merged["total_tokens"]),
            int(merged["prompt_tokens"]) + int(merged["completion_tokens"]),
        )
    # Counts are integers; only the cost keeps its decimals.
    for key in USAGE_KEYS[:3]:
        merged[key] = int(merged[key])
    merged["estimated_cost_usd"] = round(float(merged["estimated_cost_usd"]), 6)
    return merged


# ── List reducers ──────────────────────────────────────────────────────────


def merge_errors(left: list[str] | None, right: list[str] | None) -> list[str]:
    """Append ``right`` to ``left``, keeping order and dropping exact repeats.

    De-duplication is *exact* only.  A node reporting the same failure twice in
    one run is noise, but two nodes failing on the same subject for different
    reasons produce different strings and both are kept.
    """
    merged = list(left or [])
    for item in right or []:
        if item not in merged:
            merged.append(item)
    return merged


def merge_nodes(left: list[str] | None, right: list[str] | None) -> list[str]:
    """Append completed node ids, keeping the order the graph ran them in.

    This list is the frontend's progress bar, so a node that runs twice (a
    resumed graph re-entering a node) must not appear twice, and a re-run must
    not reorder what already happened.
    """
    merged = list(left or [])
    for item in right or []:
        if item not in merged:
            merged.append(item)
    return merged


# ── The state ──────────────────────────────────────────────────────────────

#: A node's return type: partial, and only the keys a node actually produced.
SupportUpdate = dict[str, Any]

class SupportState(TypedDict, total=False):
    """The state one support workflow carries between nodes (CLAUDE.md §7.3).

    ``total=False`` because a node returns a partial dict: before
    ``knowledge_retrieval`` runs, ``knowledge`` is absent rather than ``None``.
    The typed slices are the P9-1 models; this class adds only the reducers.

    ``Annotated`` on the three cumulative keys is what LangGraph reads as the
    merge rule, and is the whole reason this class exists instead of reusing
    ``backend.app.schemas.workflow.AgentState`` (which declares the same keys
    without merge rules, for specialists that do not run inside the graph).
    """

    workflow_id: NotRequired[str]
    ticket_id: str
    ticket_reference: str
    customer_id: NotRequired[str | None]
    subject: NotRequired[str]
    body: NotRequired[str]

    classification: NotRequired[Classification | None]
    severity: NotRequired[SeverityAssessment | None]
    customer_context: NotRequired[CustomerContext | None]
    knowledge: NotRequired[KnowledgeFindings | None]
    diagnosis: NotRequired[Diagnosis | None]
    plan: NotRequired[ResolutionPlan | None]
    escalation: NotRequired[EscalationDecisionModel | None]
    risk: NotRequired[RiskAssessment | None]
    summary: NotRequired[TicketSummaryModel | None]

    token_usage: Annotated[dict[str, Any], merge_usage]
    errors: Annotated[list[str], merge_errors]
    completed_nodes: Annotated[list[str], merge_nodes]

    current_node: NotRequired[str | None]

#: The plain keys the workflow service seeds before the first node runs
#: (``agents.state`` has no opinion about *which* ticket, only how to merge).
INITIAL_STATE_KEYS: tuple[str, ...] = (
    "ticket_id",
    "ticket_reference",
    "customer_id",
    "subject",
    "body",
    "workflow_id",
)


def initial_state(ticket_id: str, ticket_reference: str = "") -> dict[str, Any]:
    """Seed the state a run starts from.

    Every reducer field starts empty and explicit, so the first checkpoint a
    store holds is complete even though no node has run yet — the UI polls
    ``/workflow`` between ``create_run`` and the first node.
    """
    return {
        "ticket_id": ticket_id,
        "ticket_reference": ticket_reference,
        "token_usage": empty_usage(),
        "errors": [],
        "completed_nodes": [],
        "current_node": None,
    }


def as_agent_state(state: SupportState) -> AgentState:
    """Narrow a ``SupportState`` to the agent vocabulary in the schema module.

    The two are the same keys by design (P9-1 declared ``AgentState`` without
    reducers); this is the single place that says so, and it is a no-op at
    runtime because ``TypedDict`` is erased to ``dict``.
    """
    return state  # type: ignore[return-value]


__all__ = [
    "EXTRA_USAGE_KEYS",
    "INITIAL_STATE_KEYS",
    "USAGE_KEYS",
    "ZERO_USAGE",
    "SupportState",
    "SupportUpdate",
    "as_agent_state",
    "empty_usage",
    "initial_state",
    "merge_errors",
    "merge_nodes",
    "merge_usage",
    "normalise_usage",
]