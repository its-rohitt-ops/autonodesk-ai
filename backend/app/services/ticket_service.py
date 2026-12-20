"""Ticket service layer (Phase 4 — P4-2).

Implements ``docs/API_TICKETS_CUSTOMERS.md`` §3 business rules behind the
``/api/v1/tickets`` router.  Three rules from the contract shape this module:

* **Bodies are validated by hand**, not by FastAPI's request-model machinery:
  a bad enum or a blank subject must return ``400 {"detail": ...}``, and
  FastAPI's default would answer ``422`` (contract §0).
* **The service owns the transaction.**  Repositories flush but never commit
  (``BaseRepository`` docstring); this module commits once per request.
* **Sessions are sync.**  The engine is async (``create_async_engine``), so
  every route opens a sync session on ``engine.sync_engine`` — the same
  pattern ``create_demo_token_for_email`` uses (``core/security.py``).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.models.entities import (
    Customer,
    Escalation,
    Incident,
    Profile,
    Subscription,
    Ticket,
    TicketMessage,
    WorkflowEvent,
    WorkflowRun,
    Workspace,
)
from backend.app.repositories.repositories import (
    EscalationRepository,
    SubscriptionRepository,
    TicketMessageRepository,
    TicketRepository,
    WorkspaceRepository,
)
from backend.app.schemas.common import Category, Channel, Severity, TicketStatus

# ── Error type ──────────────────────────────────────────────────────────────


class TicketServiceError(Exception):
    """A business-rule failure the router maps to an HTTP status.

    ``status_code`` is the code the contract promises (400/404/409); the
    router turns this into ``{"detail": message}``.
    """

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ── Hand validation (contract §0: 400, never 422) ───────────────────────────


def _require_dict(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise TicketServiceError("request body must be a JSON object", 400)
    return body


def _require_str(body: dict[str, Any], field: str, *, max_len: int, strip: bool = True) -> str:
    value = body.get(field)
    if not isinstance(value, str):
        raise TicketServiceError(f"'{field}' must be a string", 400)
    value = value.strip() if strip else value
    if not value:
        raise TicketServiceError(f"'{field}' must not be blank", 400)
    if len(value) > max_len:
        raise TicketServiceError(f"'{field}' must be at most {max_len} characters", 400)
    return value


def _optional_str(body: dict[str, Any], field: str) -> str | None:
    value = body.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TicketServiceError(f"'{field}' must be a string", 400)
    return value


def _enum_value(body: dict[str, Any], field: str, enum: type[Any]) -> Any:
    """Read an enum field; unknown value → 400 (contract §3.1, §3.2)."""
    value = body.get(field)
    if value is None:
        return None
    try:
        return enum(value)
    except ValueError:
        allowed = ", ".join(member.value for member in enum)
        raise TicketServiceError(
            f"'{field}' must be one of: {allowed}", 400
        ) from None


# ── Pagination (contract §2) ────────────────────────────────────────────────

MAX_PAGE_SIZE = 100


def clamp_pagination(page: int | None, page_size: int | None) -> tuple[int, int]:
    """Normalise ``page``/``page_size``: min 1, ``page_size`` capped at 100."""
    page = page if page is not None and page >= 1 else 1
    if page_size is None:
        size = 20
    elif page_size < 1:
        size = 1
    else:
        size = min(page_size, MAX_PAGE_SIZE)
    return page, size


# ── Serialisation (DB → API mapping, contract §5) ───────────────────────────


def _iso(value: datetime | None) -> str | None:
    """Naive UTC → ISO-8601 with a trailing ``Z`` (contract §5 timestamps)."""
    if value is None:
        return None
    return value.isoformat() + "Z"


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _customer_status(customer: Customer, subscription: Subscription | None) -> str:
    """Derived per contract §4.3: expired → churned, past_due, trial, else active."""
    if subscription is not None:
        if subscription.status == "past_due":
            return "past_due"
        if subscription.expires_at is not None and subscription.expires_at < _utcnow():
            return "churned"
        if subscription.plan_tier.value == "free":
            return "trial"
    return "active"


def _customer_region(customer: Customer, workspace: Workspace | None) -> str:
    return workspace.region if workspace is not None else "us-east-1"


def build_customer_summary(session: Session, customer: Customer) -> dict[str, Any]:
    subscription = SubscriptionRepository(session).get_by_customer(customer.id)
    workspaces = WorkspaceRepository(session).list_by_customer(customer.id)
    workspace = workspaces[0] if workspaces else None
    return {
        "id": customer.id,
        "external_id": customer.external_id,
        "name": customer.name,
        "email": customer.email,
        "company": customer.company,
        "plan_name": customer.plan_tier.value,
        "status": _customer_status(customer, subscription),
        "is_enterprise": customer.is_enterprise,
        "region": _customer_region(customer, workspace),
        "lifetime_value": 0.0,
        "created_at": _iso(customer.created_at),
        "updated_at": _iso(customer.updated_at),
    }


def build_subscription_summary(subscription: Subscription | None) -> dict[str, Any] | None:
    if subscription is None:
        return None
    # Storage figures live on the ticket's workspace, not the subscription;
    # P4-3 supplies the customer's real numbers (contract §4.3).
    return {
        "id": subscription.id,
        "customer_id": subscription.customer_id,
        "plan": subscription.plan_tier.value,
        "seats": subscription.seats,
        "status": subscription.status,
        "renews_at": _iso(subscription.expires_at),
        "mrr": subscription.monthly_price,
        "storage_quota_gb": 0.0,
        "storage_used_gb": 0.0,
        "api_rate_limit": 0,
    }


def build_workspace_summary(workspace: Workspace | None) -> dict[str, Any] | None:
    if workspace is None:
        return None
    return {
        "id": workspace.id,
        "customer_id": workspace.customer_id,
        "name": workspace.name,
        "member_count": 0,
        "storage_used_gb": round(workspace.storage_used_bytes / 1_000_000_000, 2),
        "integrations": [],
        "sso_enabled": False,
    }


def build_ticket_summary(
    session: Session, ticket: Ticket, customer_name: str | None = None
) -> dict[str, Any]:
    """One ``TicketSummary`` row (contract §3.1), ``reference`` → ``ticket_number``."""
    if customer_name is None:
        customer = session.get(Customer, ticket.customer_id)
        customer_name = customer.name if customer is not None else ""
    has_escalation = (
        session.scalar(
            select(func.count())
            .select_from(Escalation)
            .where(Escalation.ticket_id == ticket.id)
        )
        or 0
    ) > 0
    escalation_required = has_escalation or ticket.severity in (Severity.HIGH, Severity.CRITICAL)
    return {
        "id": ticket.id,
        "ticket_number": ticket.reference,
        "subject": ticket.subject,
        "status": ticket.status.value,
        "severity": ticket.severity.value if ticket.severity else None,
        "category": ticket.category.value if ticket.category else None,
        "customer_id": ticket.customer_id,
        "customer_name": customer_name,
        "channel": ticket.channel.value,
        "created_at": _iso(ticket.created_at),
        "updated_at": _iso(ticket.updated_at),
        "escalation_required": escalation_required,
    }


def build_ticket_message(
    session: Session, message: TicketMessage, ticket: Ticket | None = None
) -> dict[str, Any]:
    """One ``TicketMessage`` row: ``author_type`` → ``role``, ``is_internal`` → ``internal``."""
    if ticket is None:
        ticket = session.get(Ticket, message.ticket_id)
    author_name = "system"
    if message.author_type == "agent" and message.author_id:
        profile = session.get(Profile, message.author_id)
        if profile is not None:
            author_name = profile.full_name or profile.email
    elif message.author_type == "customer" and ticket is not None:
        customer = session.get(Customer, ticket.customer_id)
        if customer is not None:
            author_name = customer.name
    return {
        "id": message.id,
        "ticket_id": message.ticket_id,
        "role": message.author_type,
        "author_name": author_name,
        "body": message.body,
        "internal": message.is_internal,
        "attachments": [],  # no attachment storage in v1 (CLAUDE.md §1)
        "created_at": _iso(message.created_at),
    }


def build_escalation_summary(escalation: Escalation, ticket: Ticket | None) -> dict[str, Any]:
    """One ``Escalation`` (contract §3.7).

    ``priority`` and ``created_by`` are not columns on ``escalations``; v1
    defaults them (recorded in TASKS.md P4-2 notes)."""
    return {
        "id": escalation.id,
        "ticket_id": escalation.ticket_id,
        "ticket_number": ticket.reference if ticket is not None else "",
        "reason": escalation.reason,
        "priority": "normal",
        "status": escalation.status,
        "created_by": "human",
        "assigned_team": escalation.team,
        "created_at": _iso(escalation.created_at),
        "resolved_at": _iso(escalation.resolved_at),
    }


def build_incident_summary(incident: Incident | None) -> dict[str, Any] | None:
    if incident is None:
        return None
    return {
        "id": incident.id,
        "title": incident.title,
        "description": incident.description,
        "severity": incident.severity.value,
        "status": incident.status,
        "started_at": _iso(incident.started_at),
        "resolved_at": _iso(incident.resolved_at),
    }


def build_workflow_state(run: WorkflowRun | None) -> dict[str, Any] | None:
    """Shape the latest run's ``state`` JSON into ``WorkflowState`` (contract §3.9).

    The raw ``state`` blob is never exposed (contract §5); the shaped model is.
    ``thread_id`` is checkpointer internals and never leaves the backend.
    """
    if run is None:
        return None
    state = dict(run.state or {})
    state["workflow_id"] = run.id
    state["ticket_id"] = run.ticket_id
    state["status"] = run.status
    state.setdefault("current_node", None)
    state.setdefault("completed_nodes", [])
    state.setdefault("retrieved_docs", [])
    state.setdefault("previous_cases", [])
    state.setdefault("actions", [])
    state.setdefault("errors", [])
    state.setdefault("approval_status", "not_required")
    state.setdefault("token_usage", {})
    return state


def build_workflow_event(session: Session, event: WorkflowEvent, run: WorkflowRun) -> dict[str, Any]:
    """One ``WorkflowEvent`` row (F13 observability feed)."""
    payload = dict(event.payload or {})
    payload.setdefault("tokens_in", event.tokens_in)
    payload.setdefault("tokens_out", event.tokens_out)
    payload.setdefault("cost_usd", event.cost_usd)
    return {
        "id": event.id,
        "workflow_id": run.id,
        "ticket_id": run.ticket_id,
        "event_type": event.event_type,
        "node": event.node,
        "tool": payload.get("tool"),
        "message": payload.get("message", ""),
        "duration_ms": event.duration_ms,
        "payload": payload,
        "created_at": _iso(event.created_at),
    }


# ── Lookups ─────────────────────────────────────────────────────────────────


def get_ticket(session: Session, ticket_id: str) -> Ticket:
    """Find a ticket by uuid **or** human reference ``CD-1001`` (contract §3.3)."""
    ticket = session.get(Ticket, ticket_id)
    if ticket is None:
        ticket = TicketRepository(session).get_by_reference(ticket_id)
    if ticket is None:
        raise TicketServiceError("ticket not found", 404)
    return ticket


# ── Writes ──────────────────────────────────────────────────────────────────


def create_ticket(session: Session, body: Any) -> Ticket:
    """``POST /tickets`` (F1) — contract §3.2.

    Validates the body by hand (400s), requires the customer (404), inserts
    the ticket with ``status="new"`` and null classification fields — the
    workflow sets those, not the API — plus exactly one customer message.
    The workflow does **not** start (F1 creates a record, it does not spend
    LLM budget).
    """
    body = _require_dict(body)
    subject = _require_str(body, "subject", max_len=300)
    text = _require_str(body, "body", max_len=20_000)
    customer_id = _require_str(body, "customer_id", max_len=36)
    channel = _enum_value(body, "channel", Channel) or Channel.WEB
    workspace_id = _optional_str(body, "workspace_id")
    incident_id = _optional_str(body, "incident_id")

    customer = session.get(Customer, customer_id)
    if customer is None:
        raise TicketServiceError("customer not found", 404)

    if workspace_id is not None:
        workspace = session.get(Workspace, workspace_id)
        if workspace is None or workspace.customer_id != customer_id:
            raise TicketServiceError("workspace does not belong to the customer", 400)

    ticket = TicketRepository(session).create(
        reference=_next_reference(session),
        customer_id=customer_id,
        workspace_id=workspace_id,
        subject=subject,
        body=text,
        status=TicketStatus.NEW,
        category=None,
        severity=None,
        summary=None,
        channel=channel,
        incident_id=incident_id,
    )
    TicketMessageRepository(session).create(
        ticket_id=ticket.id,
        author_type="customer",
        author_id=customer_id,
        body=text,
        is_internal=False,
    )
    session.commit()
    return ticket


_REFERENCE_RE = re.compile(r"^CD-(\d+)$")


def _next_reference(session: Session) -> str:
    """Next free ``CD-<n>`` reference, assigned under the same transaction."""
    rows = session.scalars(select(Ticket.reference)).all()
    highest = 1000
    for reference in rows:
        match = _REFERENCE_RE.match(reference or "")
        if match:
            highest = max(highest, int(match.group(1)))
    return f"CD-{highest + 1}"


def patch_ticket(session: Session, ticket: Ticket, body: Any) -> Ticket:
    """``PATCH /tickets/{id}`` — contract §3.4.

    Every field optional, at least one required (empty object → 400).
    ``resolved``/``closed`` are terminal: a PATCH away from them is a 409,
    because reopening is a workflow action, not an API call.
    """
    body = _require_dict(body)
    updates: dict[str, Any] = {}

    if "status" in body and body["status"] is not None:
        new_status = _enum_value(body, "status", TicketStatus)
        if new_status is None:
            raise TicketServiceError("'status' must be a valid TicketStatus", 400)
        if ticket.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
            raise TicketServiceError(
                f"cannot change status from {ticket.status.value}", 409
            )
        updates["status"] = new_status

    if "severity" in body and body["severity"] is not None:
        new_severity = _enum_value(body, "severity", Severity)
        if new_severity is None:
            raise TicketServiceError("'severity' must be a valid Severity", 400)
        updates["severity"] = new_severity

    if not updates:
        raise TicketServiceError("at least one of status or severity is required", 400)

    for key, value in updates.items():
        setattr(ticket, key, value)
    session.commit()
    return ticket


def add_reply(session: Session, ticket: Ticket, body: Any, actor_id: str | None) -> TicketMessage:
    """``POST /tickets/{id}/reply`` — contract §3.5.

    The final/edited reply an agent sends after reviewing the AI's proposal
    (F12); it does not run the workflow.
    """
    body = _require_dict(body)
    text = _require_str(body, "body", max_len=20_000)
    internal = body.get("internal", False)
    if not isinstance(internal, bool):
        raise TicketServiceError("'internal' must be a boolean", 400)

    message = TicketMessageRepository(session).create(
        ticket_id=ticket.id,
        author_type="agent",
        author_id=actor_id,
        body=text,
        is_internal=internal,
    )
    session.commit()
    return message


def request_info(session: Session, ticket: Ticket, body: Any) -> tuple[TicketMessage, Ticket]:
    """``POST /tickets/{id}/request-info`` — contract §3.6.

    Writes one customer-visible message numbering the questions and sets
    ``status = "waiting_on_customer"`` in the same transaction.
    """
    body = _require_dict(body)
    questions = body.get("questions")
    if not isinstance(questions, list) or not questions:
        raise TicketServiceError("'questions' must be a non-empty array", 400)
    if len(questions) > 10:
        raise TicketServiceError("'questions' must have at most 10 items", 400)
    cleaned: list[str] = []
    for item in questions:
        if not isinstance(item, str) or not item.strip():
            raise TicketServiceError("each question must be a non-blank string", 400)
        if len(item.strip()) > 500:
            raise TicketServiceError("each question must be at most 500 characters", 400)
        cleaned.append(item.strip())

    numbered = "\n".join(f"{i}. {q}" for i, q in enumerate(cleaned, start=1))
    message = TicketMessageRepository(session).create(
        ticket_id=ticket.id,
        author_type="agent",
        author_id=None,
        body=f"We need a little more information to continue:\n\n{numbered}",
        is_internal=False,
    )
    ticket.status = TicketStatus.WAITING_ON_CUSTOMER
    session.commit()
    return message, ticket


def escalate_ticket(session: Session, ticket: Ticket, body: Any) -> Escalation:
    """``POST /tickets/{id}/escalate`` — contract §3.7.

    ``created_by`` is ``"human"`` on this route: an AI escalation is written
    by the workflow (Phase 10), never by a client.
    """
    body = _require_dict(body)
    reason = _require_str(body, "reason", max_len=2_000)
    priority = body.get("priority", "normal")
    if priority not in ("normal", "urgent"):
        raise TicketServiceError("'priority' must be 'normal' or 'urgent'", 400)

    escalation = EscalationRepository(session).create(
        ticket_id=ticket.id,
        team="support-escalations",
        reason=reason,
        status="open",
    )
    ticket.status = TicketStatus.ESCALATED
    session.commit()
    return escalation


def start_run(session: Session, ticket: Ticket) -> WorkflowRun:
    """``POST /tickets/{id}/run`` — contract §3.8 (execution lands in Phase 10).

    Phase 4 enforces the conflict rules only; the graph itself is Phase 10.
    """
    runs = session.scalars(
        select(WorkflowRun)
        .where(WorkflowRun.ticket_id == ticket.id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(1)
    ).all()
    latest = runs[0] if runs else None
    if latest is not None and latest.status == "waiting_for_approval":
        raise TicketServiceError("workflow is waiting for approval", 409)
    if latest is not None and latest.status == "running":
        raise TicketServiceError("workflow is already running", 409)
    if ticket.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        raise TicketServiceError("ticket is already resolved", 409)

    run = WorkflowRun(
        ticket_id=ticket.id,
        status="queued",
        thread_id=f"{ticket.id}:{_utcnow().timestamp()}",
    )
    session.add(run)
    session.commit()
    return run


# ── Reads ───────────────────────────────────────────────────────────────────


def list_tickets(
    session: Session,
    *,
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    customer_id: str | None = None,
    search: str | None = None,
    page: int | None = None,
    page_size: int | None = None,
) -> dict[str, Any]:
    """``GET /tickets`` — contract §3.1.

    Filters are exact matches and combinable; ``search`` is a case-insensitive
    ``LOWER LIKE`` on subject or body.  Ordered ``created_at`` descending
    (newest first).  ``total`` counts the filtered set before pagination.
    """
    conditions = []
    if status is not None:
        conditions.append(Ticket.status == TicketStatus(status))
    if severity is not None:
        conditions.append(Ticket.severity == Severity(severity))
    if category is not None:
        conditions.append(Ticket.category == Category(category))
    if customer_id is not None:
        conditions.append(Ticket.customer_id == customer_id)
    if search is not None:
        if len(search) > 200:
            raise TicketServiceError("'search' must be at most 200 characters", 400)
        pattern = f"%{search.lower()}%"
        conditions.append(
            or_(
                func.lower(Ticket.subject).like(pattern),
                func.lower(Ticket.body).like(pattern),
            )
        )

    base = select(Ticket)
    if conditions:
        base = base.where(*conditions)

    total = session.scalar(
        select(func.count()).select_from(Ticket).where(*conditions) if conditions
        else select(func.count()).select_from(Ticket)
    )
    page_no, size = clamp_pagination(page, page_size)
    rows = session.scalars(
        base.order_by(Ticket.created_at.desc()).limit(size).offset((page_no - 1) * size)
    ).all()

    customer_names = _customer_names(session, [t.customer_id for t in rows])
    return {
        "items": [build_ticket_summary(session, t, customer_names.get(t.customer_id)) for t in rows],
        "total": total or 0,
        "page": page_no,
        "page_size": size,
    }


def get_ticket_detail(session: Session, ticket: Ticket) -> dict[str, Any]:
    """``GET /tickets/{id}`` — contract §3.3.  ``{id}`` may be uuid or ``CD-1001``.

    ``messages`` deliberately includes internal notes: this route is behind
    the agent guard, and an agent's screen must show the internal thread.
    """
    customer = session.get(Customer, ticket.customer_id)
    if customer is None:  # pragma: no cover — FK guarantees it
        raise TicketServiceError("ticket not found", 404)

    subscription = SubscriptionRepository(session).get_by_customer(customer.id)
    workspaces = WorkspaceRepository(session).list_by_customer(customer.id)
    workspace = (
        session.get(Workspace, ticket.workspace_id)
        if ticket.workspace_id
        else (workspaces[0] if workspaces else None)
    )

    history = (
        TicketRepository(session)
        .list_by_customer(customer.id, limit=6)
    )
    history = [t for t in history if t.id != ticket.id][:5]

    latest_run = session.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.ticket_id == ticket.id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(1)
    )
    escalation = session.scalar(
        select(Escalation)
        .where(Escalation.ticket_id == ticket.id)
        .order_by(Escalation.created_at.desc())
        .limit(1)
    )
    incident = session.get(Incident, ticket.incident_id) if ticket.incident_id else None

    messages = TicketMessageRepository(session).list_by_ticket(ticket.id, include_internal=True)

    detail = build_ticket_summary(session, ticket, customer.name)
    detail.update(
        {
            "body": ticket.body,
            "summary": ticket.summary,
            "severity_reason": ticket.severity_reason,
            "assigned_to": None,  # not a column yet (contract §5); [] / null until a migration
            "resolved_at": None,
            "tags": [],
            "messages": [build_ticket_message(session, m, ticket) for m in messages],
            "customer": build_customer_summary(session, customer),
            "subscription": build_subscription_summary(subscription),
            "workspace": build_workspace_summary(workspace),
            "history": [
                build_ticket_summary(session, t, customer.name) for t in history
            ],
            "workflow": build_workflow_state(latest_run),
            "resolution_actions": [],  # Phase 10 writes them; read side lands with the graph
            "escalation": (
                build_escalation_summary(escalation, ticket) if escalation else None
            ),
            "incident": build_incident_summary(incident),
        }
    )
    return detail


def get_workflow_state(session: Session, ticket: Ticket) -> dict[str, Any] | None:
    """``GET /tickets/{id}/workflow`` — latest run's shaped state, or ``None``."""
    run = session.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.ticket_id == ticket.id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(1)
    )
    return build_workflow_state(run)


def get_workflow_events(session: Session, ticket: Ticket) -> list[dict[str, Any]]:
    """``GET /tickets/{id}/events`` — events of the latest run, ordered by sequence."""
    run = session.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.ticket_id == ticket.id)
        .order_by(WorkflowRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        return []
    events = session.scalars(
        select(WorkflowEvent)
        .where(WorkflowEvent.run_id == run.id)
        .order_by(WorkflowEvent.sequence)
    ).all()
    return [build_workflow_event(session, e, run) for e in events]


def _customer_names(session: Session, customer_ids: list[str]) -> dict[str, str]:
    """One batched lookup for the queue's ``customer_name`` column (no N+1)."""
    ids = {cid for cid in customer_ids if cid}
    if not ids:
        return {}
    rows = session.execute(
        select(Customer.id, Customer.name).where(Customer.id.in_(ids))
    ).all()
    return {row[0]: row[1] for row in rows}


__all__ = [
    "TicketServiceError",
    "add_reply",
    "build_customer_summary",
    "build_escalation_summary",
    "build_ticket_message",
    "build_ticket_summary",
    "clamp_pagination",
    "create_ticket",
    "escalate_ticket",
    "get_ticket",
    "get_ticket_detail",
    "get_workflow_events",
    "get_workflow_state",
    "list_tickets",
    "patch_ticket",
    "request_info",
    "start_run",
]