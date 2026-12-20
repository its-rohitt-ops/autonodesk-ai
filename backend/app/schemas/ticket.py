"""Ticket API response schemas (Phase 4 — P4-2).

Every shape in this module is the Python mirror of a TypeScript type in
``docs/API_TICKETS_CUSTOMERS.md`` §2–§3 (and ``docs/API_CONTRACT.md`` for
``WorkflowState`` / ``WorkflowEvent`` / ``ResolutionAction``).  The DB → API
mapping (field renames, derived fields, unit conversions) is documented in
§5 of the contract; this module is where those mappings are implemented.

Rules the module follows (contract §0):
* Timestamps leave as ISO-8601 UTC with a trailing ``Z``.  SQLite hands back
  naive ``datetime``s, so the wire formatter assumes UTC rather than trusting
  the value to carry a tzinfo.
* Collections are ``[]`` when empty, never ``null``.
* Unknown fields are ignored on input and never echoed on output, so no
  request body is modelled here — bodies are dicts, validated by hand in
  ``backend/app/services/ticket_service.py`` (the contract promises 400, not
  FastAPI's 422).

The enums themselves are **not** redefined here: they are imported from
``backend/app/schemas/common.py``, the single source of truth (CLAUDE.md §5).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.common import (
    Category,
    Channel,
    PlanTier,
    Severity,
    TicketStatus,
)

# ── Wire format helpers ─────────────────────────────────────────────────────


def _to_utc_iso(value: datetime | None) -> str | None:
    """Render a datetime as ``2026-12-19T09:00:00Z`` (contract §0).

    Naive datetimes (what SQLite returns) are read as UTC.  Aware ones are
    converted to UTC first, so Postgres ``timestamptz`` values serialise the
    same way.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(microsecond=0).isoformat() + "Z"
    from datetime import UTC

    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class _Serialised(BaseModel):
    """Base for every response model: ISO-8601 ``Z`` timestamps."""

    model_config = ConfigDict(from_attributes=True)

    @staticmethod
    def _iso(value: datetime | None) -> str | None:
        return _to_utc_iso(value)


# ── Shared customer-facing types (contract §4.3) ────────────────────────────
# Defined here because TicketDetail embeds them; P4-3 (customers API) re-uses
# them for its own responses rather than duplicating the shapes.


class CustomerSummary(_Serialised):
    """The ``Customer`` the frontend needs inside a ticket detail response.

    ``status`` and ``region`` are derived (contract §5) — not columns on
    ``customers`` — so they are computed by the service, not read here.
    """

    id: str
    external_id: str
    name: str
    email: str
    company: str | None
    plan_name: PlanTier
    status: str
    is_enterprise: bool
    region: str
    lifetime_value: float
    created_at: str
    updated_at: str


class SubscriptionSummary(_Serialised):
    """Billing context for the ticket's customer (contract §4.3)."""

    id: str
    customer_id: str
    plan: PlanTier
    seats: int
    status: str
    renews_at: str | None
    mrr: float
    storage_quota_gb: float
    storage_used_gb: float
    api_rate_limit: int


class WorkspaceSummary(_Serialised):
    """The workspace a ticket was filed against (contract §4.3)."""

    id: str
    customer_id: str
    name: str
    member_count: int
    storage_used_gb: float
    integrations: list[str]
    sso_enabled: bool


# ── Tickets (contract §3) ───────────────────────────────────────────────────


class TicketSummary(_Serialised):
    """One row of the ticket queue (contract §3.1).

    ``reference`` is renamed to ``ticket_number`` on the wire: the database
    keeps its own vocabulary, the API speaks the domain's (§5).
    """

    id: str
    ticket_number: str
    subject: str
    status: TicketStatus
    severity: Severity | None
    category: Category | None
    customer_id: str
    customer_name: str
    channel: Channel
    created_at: str
    updated_at: str
    escalation_required: bool


class Ticket(TicketSummary):
    """The ``Ticket`` returned by ``POST /tickets`` and ``PATCH /tickets/{id}``.

    The contract types both as ``Ticket``; the summary shape already carries
    every field it lists, so ``Ticket`` adds the ones an agent screen needs
    immediately after a write.
    """

    summary: str | None = None
    severity_reason: str | None = None


class TicketDetail(Ticket):
    """``GET /tickets/{id}`` (contract §3.3).

    ``messages`` deliberately includes internal notes — this route is behind
    the agent guard, and an agent's screen must show the internal thread.
    """

    body: str
    assigned_to: str | None = None
    resolved_at: str | None = None
    tags: list[str] = Field(default_factory=list)
    messages: list[TicketMessage] = Field(default_factory=list)
    customer: CustomerSummary
    subscription: SubscriptionSummary | None = None
    workspace: WorkspaceSummary | None = None
    history: list[TicketSummary] = Field(default_factory=list)
    workflow: WorkflowState | None = None
    resolution_actions: list[ResolutionAction] = Field(default_factory=list)
    escalation: Escalation | None = None
    incident: Incident | None = None


class TicketMessage(_Serialised):
    """One message on a thread (contract §5 renames).

    ``author_type`` → ``role``, ``is_internal`` → ``internal``.  ``attachments``
    is always ``[]``: there is no attachment storage in v1 (CLAUDE.md §1).
    """

    id: str
    ticket_id: str
    role: str
    author_name: str
    body: str
    internal: bool
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    created_at: str


class Escalation(_Serialised):
    """An escalation of a ticket to a named team (contract §3.7)."""

    id: str
    ticket_id: str
    ticket_number: str
    reason: str
    priority: str
    status: str
    created_by: str
    assigned_team: str
    created_at: str
    resolved_at: str | None = None


class Incident(_Serialised):
    """A service incident a ticket can be attached to."""

    id: str
    title: str
    description: str | None = None
    severity: Severity
    status: str
    started_at: str
    resolved_at: str | None = None


# ── Workflow-as-data, read side (docs/API_CONTRACT.md) ──────────────────────
# Produced by the graph in Phase 10 and only *read* here.  ``workflow_runs.state``
# raw JSON is never exposed (contract §5) — the shaped models below are.


class ResolutionAction(_Serialised):
    """An action a resolution plan wants to take (F8/F9)."""

    id: str
    ticket_id: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: str
    result: dict[str, Any] | None = None
    requires_approval: bool
    created_at: str
    executed_at: str | None = None


class WorkflowEvent(_Serialised):
    """One node/tool/LLM event inside a run (F13 observability)."""

    id: str
    workflow_id: str
    ticket_id: str
    event_type: str
    node: str | None = None
    tool: str | None = None
    message: str = ""
    duration_ms: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class WorkflowState(_Serialised):
    """The shaped state of the latest run (``docs/API_CONTRACT.md``)."""

    workflow_id: str
    ticket_id: str
    status: str
    current_node: str | None = None
    completed_nodes: list[str] = Field(default_factory=list)
    classification: dict[str, Any] | None = None
    severity: Severity | None = None
    severity_reason: str | None = None
    customer_context: dict[str, Any] | None = None
    retrieved_docs: list[dict[str, Any]] = Field(default_factory=list)
    previous_cases: list[dict[str, Any]] = Field(default_factory=list)
    diagnosis: dict[str, Any] | None = None
    resolution_plan: dict[str, Any] | None = None
    actions: list[ResolutionAction] = Field(default_factory=list)
    risk: dict[str, Any] | None = None
    escalation_required: bool = False
    escalation_reason: str | None = None
    approval_status: str = "not_required"
    approval_request_id: str | None = None
    final_response: str | None = None
    ticket_summary: str | None = None
    errors: list[str] = Field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None
    duration_ms: float | None = None
    token_usage: dict[str, Any] = Field(default_factory=dict)


# ── Pagination envelope (contract §2) ───────────────────────────────────────


class TicketPage(BaseModel):
    """``Page<TicketSummary>`` — one pager for every list route."""

    items: list[TicketSummary]
    total: int
    page: int
    page_size: int


__all__ = [
    "CustomerSummary",
    "Escalation",
    "Incident",
    "ResolutionAction",
    "SubscriptionSummary",
    "Ticket",
    "TicketDetail",
    "TicketMessage",
    "TicketPage",
    "WorkflowEvent",
    "WorkflowState",
    "WorkspaceSummary",
]