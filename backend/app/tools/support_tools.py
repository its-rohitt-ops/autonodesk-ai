"""Read-only support tools — PLAN_PHASE.md P6-2.

Five tools, none of which writes and none of which needs approval (the policy
table says so).  Each is a plain ``async`` function that opens its own sync
database session (same pattern as the API layer: ``Session(get_sync_engine())``),
and returns JSON-friendly ``dict``/``list`` data so the workflow graph, the
LangChain binding and the MCP server all see the same shape.

Tool failures raise; the registry (P6-1) turns any exception into
``ToolResult(ok=False)`` — the tools themselves never swallow errors.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.app.core.database import get_sync_engine
from backend.app.repositories.repositories import (
    CustomerRepository,
    IncidentRepository,
    SubscriptionRepository,
    TicketRepository,
)
from backend.app.tools.registry import get_tool_registry


def _session() -> Session:
    return Session(get_sync_engine())


# ── Tool implementations ────────────────────────────────────────────────────


async def get_customer(customer_id: str) -> dict[str, Any]:
    """Look up a customer account by id. Returns {id, name, email, company, plan_tier, is_enterprise}."""
    with _session() as session:
        customer = CustomerRepository(session).get(customer_id)
        if customer is None:
            raise LookupError(f"customer '{customer_id}' not found")
        return {
            "id": customer.id,
            "name": customer.name,
            "email": customer.email,
            "company": customer.company,
            "plan_tier": str(customer.plan_tier),
            "is_enterprise": customer.is_enterprise,
        }


async def get_subscription(customer_id: str) -> dict[str, Any]:
    """Get the billing subscription for a customer. Returns {plan_tier, seats, monthly_price, status}."""
    with _session() as session:
        subscription = SubscriptionRepository(session).get_by_customer(customer_id)
        if subscription is None:
            raise LookupError(f"no subscription for customer '{customer_id}'")
        return {
            "plan_tier": str(subscription.plan_tier),
            "seats": subscription.seats,
            "monthly_price": subscription.monthly_price,
            "status": subscription.status,
            "started_at": _iso(subscription.started_at),
            "expires_at": _iso(subscription.expires_at),
        }


async def get_ticket_history(customer_id: str, limit: int = 10) -> list[dict[str, Any]]:
    """Previous tickets for a customer, newest first. Returns [{id, reference, subject, category, status, severity, created_at}]."""
    limit = max(1, min(int(limit), 50))
    with _session() as session:
        tickets = TicketRepository(session).list_by_customer(customer_id, limit=limit)
        return [
            {
                "id": t.id,
                "reference": t.reference,
                "subject": t.subject,
                "category": str(t.category) if t.category else None,
                "status": str(t.status),
                "severity": str(t.severity) if t.severity else None,
                "created_at": _iso(t.created_at),
            }
            for t in tickets
        ]


async def search_docs(query: str, top_k: int = 5, mode: str = "hybrid") -> list[dict[str, Any]]:
    """Search the knowledge base (hybrid semantic + keyword retrieval). Returns [{id, title, source, snippet, score}]."""
    from backend.app.services.knowledge_service import search_knowledge

    result = search_knowledge(query, top_k=int(top_k), mode=mode)
    return result["results"]


async def check_service_status(product: str | None = None) -> dict[str, Any]:
    """Check for open service incidents. Returns {status: 'operational'|'degraded'|'outage', incidents: [...]}."""
    with _session() as session:
        incidents = IncidentRepository(session).get_current()
        if product is not None:
            wanted = product.strip().lower()
            incidents = [
                i for i in incidents
                if not i.affected_products
                or wanted in {str(p).lower() for p in i.affected_products}
            ]
    if not incidents:
        status = "operational"
    elif any(str(i.severity) == "critical" for i in incidents):
        status = "outage"
    else:
        status = "degraded"
    return {
        "status": status,
        "incidents": [
            {
                "id": i.id,
                "title": i.title,
                "severity": str(i.severity),
                "affected_products": list(i.affected_products or []),
                "started_at": _iso(i.started_at),
            }
            for i in incidents
        ],
    }


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


# ── Registration into the shared registry ───────────────────────────────────

_READ_ONLY_TOOLS: list[tuple[str, str, Any]] = [
    (
        "get_customer",
        "Look up a customer account by id: name, email, company, plan tier, enterprise flag.",
        get_customer,
    ),
    (
        "get_subscription",
        "Get a customer's billing subscription: plan tier, seats, monthly price, status.",
        get_subscription,
    ),
    (
        "get_ticket_history",
        "List a customer's previous tickets (reference, subject, category, status, severity).",
        get_ticket_history,
    ),
    (
        "search_docs",
        "Search the CloudDesk knowledge base with hybrid semantic + keyword retrieval.",
        search_docs,
    ),
    (
        "check_service_status",
        "Check open CloudDesk service incidents; returns operational, degraded or outage.",
        check_service_status,
    ),
]

for _name, _description, _fn in _READ_ONLY_TOOLS:
    get_tool_registry().register(_name, _description, _fn)