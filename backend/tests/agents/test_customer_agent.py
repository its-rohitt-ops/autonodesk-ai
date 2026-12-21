"""CustomerAgent — P9-3 tests.

Tests that exercise the tool registry (not internal helpers) by stubbing the
registry with known-returning tools.  No database needed.
"""

from __future__ import annotations

import pytest

from agents.specialists import CustomerAgent
from backend.app.tools.registry import ToolRegistry


def _registry_with_customer(
    customer_id: str, *, found: bool = True, plan: str = "pro"
) -> ToolRegistry:
    """A registry whose ``get_customer`` returns a canned answer."""

    async def get_customer(customer_id: str) -> dict:
        if not found:
            raise LookupError(f"customer '{customer_id}' not found")
        return {
            "id": customer_id,
            "name": "Test Corp",
            "email": "admin@testcorp.com",
            "plan_tier": plan,
            "is_enterprise": plan == "enterprise",
        }

    async def get_subscription(customer_id: str) -> dict:
        return {
            "id": customer_id,
            "plan_tier": plan,
            "seats": 10,
            "used_seats": 5,
            "monthly_price": 99.0,
            "status": "active",
        }

    async def get_ticket_history(customer_id: str, limit: int = 10) -> list:
        return []

    reg = ToolRegistry()
    reg.register("get_customer", "test", get_customer)
    reg.register("get_subscription", "test", get_subscription)
    reg.register("get_ticket_history", "test", get_ticket_history)
    return reg


@pytest.mark.asyncio
async def test_known_customer_returns_context() -> None:
    agent = CustomerAgent(registry=_registry_with_customer("cust-001"))
    result = await agent.run(customer_id="cust-001")
    assert result.found is True
    assert result.customer is not None
    assert result.customer.customer_id == "cust-001"
    assert result.customer.name == "Test Corp"
    assert result.subscription is not None


@pytest.mark.asyncio
async def test_unknown_customer_returns_not_found() -> None:
    agent = CustomerAgent(
        registry=_registry_with_customer("nonexistent", found=False)
    )
    result = await agent.run(customer_id="nonexistent")
    assert result.found is False
    assert result.customer is not None  # always a stub with at least customer_id
    assert result.subscription is None


@pytest.mark.asyncio
async def test_context_includes_subscription() -> None:
    agent = CustomerAgent(registry=_registry_with_customer("cust-001", plan="enterprise"))
    result = await agent.run(customer_id="cust-001")
    assert result.subscription is not None
    assert result.subscription.seats == 10


@pytest.mark.asyncio
async def test_context_recent_tickets_returns_empty_list() -> None:
    agent = CustomerAgent(registry=_registry_with_customer("cust-001"))
    result = await agent.run(customer_id="cust-001")
    assert result.prior_tickets == []


@pytest.mark.asyncio
async def test_workspaces_is_list() -> None:
    agent = CustomerAgent(registry=_registry_with_customer("cust-001"))
    result = await agent.run(customer_id="cust-001")
    assert isinstance(result.workspaces, list)