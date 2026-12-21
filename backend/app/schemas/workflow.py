"""Pydantic contracts for the specialist-agent workflow (P9-1, CLAUDE.md §7.1).

One module holds every model a specialist returns and every slice of the
``WorkflowState`` the graph threads between nodes.  Keeping them here — and
only here — gives the whole agent layer a single vocabulary:

* the **output schemas** (``Classification``, ``SeverityAssessment``, …) are
  what ``call_structured`` is asked to produce, so a specialist can never
  return prose where a typed answer belongs;
* the **state schemas** (``CustomerContext``, ``Evidence``, ``Diagnosis``, …)
  are what nodes read and write, so a node's output is the next node's input
  with no ad-hoc dicts in between.

Three conventions follow from ``backend/app/schemas/ticket.py`` and must not
drift:

* every model sets ``extra="forbid"`` — a field the model invented is an error
  at parse time, not a silently ignored value downstream (CLAUDE.md §10, N5);
* enums come from ``backend/app/schemas/common.py``, the single source of
  truth (CLAUDE.md §5) — none is redefined here;
* timestamps are plain strings and lists default to ``[]``, never ``None``, so
  ``workflow_runs.state`` round-trips through JSON unchanged.

No model here performs I/O and no module imports SQLAlchemy: these are the
wire format between agents, nothing more (CLAUDE.md §4.2 — agents never write
SQL directly).
"""

from __future__ import annotations

from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.common import Category, Severity, StrEnum

# ── Base ───────────────────────────────────────────────────────────────────


class _Model(BaseModel):
    """Base for every workflow model: strict on unknown fields.

    ``extra="forbid"`` is the point.  A model that answers with a field nobody
    asked for has answered wrongly, and Phase 10 would carry that guess
    forward into a reply.  Failing at the boundary is cheaper than debugging
    it three nodes later.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ── Shared scalars ─────────────────────────────────────────────────────────

RiskLevel = Literal["low", "medium", "high"]
RetrievalMode = Literal["hybrid", "semantic", "keyword"]
ActionKind = Literal[
    "update_ticket",
    "create_refund_request",
    "reset_demo_setting",
    "send_reply",
    "escalate",
]
EscalationTeam = Literal[
    "billing",
    "security",
    "account_deletion",
    "data_recovery",
    "engineering",
]


# ── Support Supervisor (§7.1) ─────────────────────────────────────────────


class Classification(_Model):
    """F2 — one category out of the 10 plus a one-line summary.

    ``confidence`` is the model's own uncertainty (0.0–1.0).  It is recorded
    because the workflow uses it: a low-confidence classification is a signal
    to escalate, not a reason to hide the number.
    """

    category: Category
    summary: str = Field(min_length=1, max_length=300)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    keywords: list[str] = Field(default_factory=list)


class SeverityAssessment(_Model):
    """F3 — severity with the reason in the same object.

    ``reason`` is required: an agent must be able to read *why* a ticket is
    critical without re-reading the thread (CLAUDE.md §3, F3).
    """

    severity: Severity
    reason: str = Field(min_length=1, max_length=500)


class TicketSummaryModel(_Model):
    """F11 — the durable summary written to the ticket after a run."""

    summary: str = Field(min_length=1, max_length=1000)
    tags: list[str] = Field(default_factory=list)


# ── Customer Agent (§7.1) ─────────────────────────────────────────────────


class CustomerFacts(_Model):
    """The slice of the customer record the specialists reason over."""

    customer_id: str
    external_id: str = ""
    name: str = ""
    email: str = ""
    company: str | None = None
    plan: StrEnum | None = None
    status: str = ""
    is_enterprise: bool = False
    region: str = ""


class SubscriptionFacts(_Model):
    """Billing and quota facts — read, never written, by every agent."""

    seats: int | None = None
    mrr: float | None = None
    storage_quota_gb: float | None = None
    storage_used_gb: float | None = None
    api_rate_limit: int | None = None
    renews_at: str | None = None
    status: str = ""


class PriorTicket(_Model):
    """One previously filed ticket, newest first."""

    reference: str
    subject: str
    status: str
    category: Category | None = None
    severity: Severity | None = None
    created_at: str | None = None


class CustomerContext(_Model):
    """F4 — everything the investigation needs about *who* is asking.

    ``memory_notes`` is capped by the caller (``memory.long_term`` keeps 10);
    the schema does not cap it, because the cap is a memory policy, not a
    shape.  ``incidents`` holds the open-service incident titles that overlap
    this ticket.
    """

    customer: CustomerFacts
    subscription: SubscriptionFacts | None = None
    workspaces: list[str] = Field(default_factory=list)
    prior_tickets: list[PriorTicket] = Field(default_factory=list)
    memory_notes: list[str] = Field(default_factory=list)
    incidents: list[str] = Field(default_factory=list)
    found: bool = True


# ── Knowledge Agent (§7.1) ────────────────────────────────────────────────


class Evidence(_Model):
    """F5 — one cited chunk of the knowledge base.

    ``chunk_id`` is the citation: it is what makes the reply checkable, so an
    evidence item without one is useless and is rejected by ``extra="forbid"``
    plus a required field.
    """

    chunk_id: str
    article_slug: str
    title: str = ""
    heading: str = ""
    snippet: str = ""
    score: float = 0.0
    mode: RetrievalMode = "hybrid"


class PreviousCase(_Model):
    """F6 — a previously *resolved* case that looks like this one.

    ``similarity`` is the Jaccard overlap of the two tickets' token sets
    (CLAUDE.md §7.1).  It is deterministic on purpose: a model-scored
    similarity would be unauditable.
    """

    reference: str
    subject: str
    category: Category | None = None
    resolution_summary: str = ""
    root_cause: str = ""
    similarity: float = Field(default=0.0, ge=0.0, le=1.0)


class KnowledgeFindings(_Model):
    """What the Knowledge Agent returns for one ticket."""

    evidence: list[Evidence] = Field(default_factory=list)
    similar_cases: list[PreviousCase] = Field(default_factory=list)
    mode: RetrievalMode = "hybrid"
    cache_hit: bool = False


# ── Troubleshooting Agent (§7.1) ──────────────────────────────────────────


class Diagnosis(_Model):
    """F7 — probable causes plus a numbered path to the fix.

    ``steps`` is a list of plain strings; the numbering is the list order, so
    an agent reading the plan sees 1., 2., 3. without the model having to
    format anything (and without being able to renumber itself inconsistently).
    """

    probable_causes: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    service_impact: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


# ── Resolution Agent (§7.1) ───────────────────────────────────────────────


class PlannedAction(_Model):
    """One action the plan asks for.

    ``approval_required`` is never invented by the model: it is copied from
    ``ToolPolicy`` in ``ResolutionAgent.plan_actions`` (CLAUDE.md §7.4), so the
    approval gate cannot be argued away by a confident reply.
    """

    kind: ActionKind
    detail: str = ""
    tool: str | None = None
    args: dict[str, object] = Field(default_factory=dict)
    approval_required: bool = False


class ResolutionPlan(_Model):
    """F8 — the plan a human approves.

    ``customer_reply`` is the draft that leaves to the customer, so it passes
    ``validate_customer_output`` before anything is sent (N5).  ``internal_notes``
    is for the agent and is never shown to the customer.
    """

    summary: str = Field(min_length=1, max_length=1000)
    customer_reply: str = Field(default="", max_length=4000)
    internal_notes: str = Field(default="", max_length=2000)
    actions: list[PlannedAction] = Field(default_factory=list)
    grounded: bool = True


# ── Escalation Agent (§7.1) ───────────────────────────────────────────────


class EscalationDecisionModel(_Model):
    """F10 — whether to hand this to a human team, and which one.

    Named ``…Model`` to keep ``agents.rules.PolicyEscalationDecision`` (the
    deterministic rules layer) distinguishable from the model's answer.
    """

    escalation_required: bool
    team: EscalationTeam | None = None
    reason: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class RiskAssessment(_Model):
    """The gate input for the graph's routing decision (CLAUDE.md §7.3).

    ``high`` when any planned action needs approval, a policy escalation fired,
    severity is critical, an injection was detected, or output validation failed.
    """

    risk: RiskLevel = "low"
    reasons: list[str] = Field(default_factory=list)


# ── WorkflowState slices (Phase 10 threads these through the graph) ───────


class AgentState(TypedDict, total=False):
    """The keys one agent run threads through the graph.

    ``total=False`` because every node returns a **partial** dict and the
    reducers in ``agents/state.py`` merge them (CLAUDE.md §7.3).  Declared as
    a ``TypedDict`` rather than a Pydantic model because LangGraph state is
    mutated key-by-key, not parsed as a whole.

    This is the *agent* vocabulary, not the wire format: the shape the frontend
    reads is ``backend.app.schemas.ticket.WorkflowState`` (contract §5), which
    Phase 10 derives from this one.
    """

    ticket_id: str
    ticket_reference: str
    classification: Classification | None
    severity: SeverityAssessment | None
    customer_context: CustomerContext | None
    knowledge: KnowledgeFindings | None
    diagnosis: Diagnosis | None
    plan: ResolutionPlan | None
    escalation: EscalationDecisionModel | None
    risk: RiskAssessment | None
    summary: TicketSummaryModel | None
    errors: list[str]
    completed_nodes: list[str]
    current_node: str | None


__all__ = [
    "ActionKind",
    "AgentState",
    "Classification",
    "CustomerContext",
    "CustomerFacts",
    "Diagnosis",
    "EscalationDecisionModel",
    "EscalationTeam",
    "Evidence",
    "KnowledgeFindings",
    "PlannedAction",
    "PreviousCase",
    "PriorTicket",
    "ResolutionPlan",
    "RetrievalMode",
    "RiskAssessment",
    "RiskLevel",
    "SeverityAssessment",
    "SubscriptionFacts",
    "TicketSummaryModel",
]