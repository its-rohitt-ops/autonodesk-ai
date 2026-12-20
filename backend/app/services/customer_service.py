"""Customer service layer (Phase 4 — P4-3).

Implements ``docs/API_TICKETS_CUSTOMERS.md`` §4 business rules behind the
``/api/v1/customers`` router.  Follows the same patterns as
:mod:`backend.app.services.ticket_service`:

* bodies are validated by hand (400, never 422);
* the service owns the transaction;
* sessions are sync (same ``engine.sync_engine`` pattern).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.models.entities import (
    Customer,
    CustomerMemory,
    Subscription,
    Ticket,
    Workspace,
)
from backend.app.repositories.repositories import (
    CustomerMemoryRepository,
    SubscriptionRepository,
    TicketRepository,
    WorkspaceRepository,
)

# ── Error type ──────────────────────────────────────────────────────────────


class CustomerServiceError(Exception):
    """A business-rule failure the router maps to an HTTP status.

    ``status_code`` is the code the contract promises (400/404); the
    router turns this into ``{"detail": message}``.
    """

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ── Hand validation ──────────────────────────────────────────────────────────


def _require_str(value: Any, field: str, *, max_len: int) -> str:
    if not isinstance(value, str):
        raise CustomerServiceError(f"'{field}' must be a string", 400)
    if not value.strip():
        raise CustomerServiceError(f"'{field}' must not be blank", 400)
    if len(value) > max_len:
        raise CustomerServiceError(f"'{field}' must be at most {max_len} characters", 400)
    return value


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


def _iso(value: Any) -> str | None:
    """Naive UTC → ISO-8601 with a trailing ``Z`` (contract §5 timestamps)."""
    if value is None:
        return None
    return value.isoformat() + "Z"


def _utcnow() -> Any:
    from datetime import UTC, datetime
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
    """One ``Customer`` row (contract §4.1)."""
    subscription = SubscriptionRepository(session).get_by_customer(customer.id)
    workspaces = WorkspaceRepository(session).list_by_customer(customer.id)
    workspace = workspaces[0] if workspaces else None
    return {
        "id": customer.id,
        "name": customer.name,
        "email": customer.email,
        "company": customer.company,
        "plan_name": customer.plan_tier.value,
        "status": _customer_status(customer, subscription),
        "region": _customer_region(customer, workspace),
        "created_at": _iso(customer.created_at),
        "lifetime_value": 0.0,
    }


def build_customer_detail(
    session: Session, customer: Customer
) -> dict[str, Any]:
    """Build the full ``CustomerDetail`` (contract §4.2)."""
    subscription = SubscriptionRepository(session).get_by_customer(customer.id)
    workspaces = WorkspaceRepository(session).list_by_customer(customer.id)
    workspace = workspaces[0] if workspaces else None

    # Previous tickets (most recent 5)
    history = TicketRepository(session).list_by_customer(customer.id, limit=5)

    # Memory notes
    memory_notes = CustomerMemoryRepository(session).list_by_customer(customer.id, limit=20)

    detail = build_customer_summary(session, customer)
    detail.update(
        {
            "subscription": _build_subscription(subscription),
            "workspace": _build_workspace(workspace),
            "tickets": [_build_ticket_summary(t) for t in history],
            "memory": [_build_memory_note(m) for m in memory_notes],
        }
    )
    return detail


def _build_subscription(subscription: Subscription | None) -> dict[str, Any] | None:
    if subscription is None:
        return None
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


def _build_workspace(workspace: Workspace | None) -> dict[str, Any] | None:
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


def _build_ticket_summary(ticket: Ticket) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "ticket_number": ticket.reference,
        "subject": ticket.subject,
        "status": ticket.status.value,
        "severity": ticket.severity.value if ticket.severity else None,
        "category": ticket.category.value if ticket.category else None,
        "channel": ticket.channel.value,
        "created_at": _iso(ticket.created_at),
        "updated_at": _iso(ticket.updated_at),
    }


def _build_memory_note(memory: CustomerMemory) -> dict[str, Any]:
    return {
        "id": memory.id,
        "customer_id": memory.customer_id,
        "memory_type": memory.kind.value,
        "content": memory.content,
        "source_ticket_id": memory.ticket_id,
        "created_at": _iso(memory.created_at),
    }


# ── List ────────────────────────────────────────────────────────────────────


def list_customers(
    session: Session,
    *,
    search: str | None = None,
    page: int | None = None,
    page_size: int | None = None,
) -> dict[str, Any]:
    """``GET /customers`` — contract §4.1.

    Filters by optional search; ``search`` is a case-insensitive ``LOWER LIKE``
    on name, email or company.  Ordered by name ascending.  ``total`` counts the
    filtered set before pagination.
    """
    conditions = []
    if search is not None:
        if len(search) > 200:
            raise CustomerServiceError("'search' must be at most 200 characters", 400)
        pattern = f"%{search.lower()}%"
        conditions.append(
            or_(
                func.lower(Customer.name).like(pattern),
                func.lower(Customer.email).like(pattern),
                func.lower(Customer.company).like(pattern),
            )
        )

    total = session.scalar(
        select(func.count()).select_from(Customer).where(*conditions)
        if conditions
        else select(func.count()).select_from(Customer)
    )
    page_no, size = clamp_pagination(page, page_size)
    base = select(Customer)
    if conditions:
        base = base.where(*conditions)
    rows = session.scalars(
        base.order_by(Customer.name).limit(size).offset((page_no - 1) * size)
    ).all()

    return {
        "items": [build_customer_summary(session, c) for c in rows],
        "total": total or 0,
        "page": page_no,
        "page_size": size,
    }


# ── Detail ──────────────────────────────────────────────────────────────────


def get_customer(session: Session, customer_id: str) -> Customer:
    """Find a customer by uuid (contract §4.2)."""
    customer = session.get(Customer, customer_id)
    if customer is None:
        raise CustomerServiceError("customer not found", 404)
    return customer


def get_customer_detail(
    session: Session, customer_id: str
) -> dict[str, Any]:
    """``GET /customers/{id}`` — contract §4.2.  Returns the full ``CustomerDetail``."""
    customer = get_customer(session, customer_id)
    return build_customer_detail(session, customer)


__all__ = [
    "CustomerServiceError",
    "build_customer_detail",
    "build_customer_summary",
    "clamp_pagination",
    "get_customer",
    "get_customer_detail",
    "list_customers",
]