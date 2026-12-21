"""Tool policy, registry and tool tests — Phase 6 (P6-1..P6-3).

Covers the PLAN_PHASE.md Phase 6 checklist:

- reads need no approval; ``update_ticket`` needs none;
- ``reset_demo_setting`` and ``create_refund_request`` require approval;
- unknown tools require approval and never execute;
- a tool exception becomes ``ToolResult(ok=False)`` — never a crash;
- the timeout uses ``TOOL_TIMEOUT_SECONDS``;
- the demo checkpoint: calling ``create_refund_request`` through the registry
  without ``approved=True`` writes nothing to the database.
"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from backend.app.core.database import reset_sync_engine
from backend.app.models.entities import (
    Base,
    Customer,
    Subscription,
    Ticket,
    Workspace,
)
from backend.app.schemas.common import PlanTier, Severity, TicketStatus
from backend.app.tools.policy import ToolPolicy, ToolPolicyEntry, default_policy
from backend.app.tools.registry import (
    ToolRegistry,
    get_tool_registry,
    reset_tool_registry,
)

# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    """File-backed SQLite engine; per-test path (never ``:memory:``)."""
    return create_engine(f"sqlite:///{tmp_path / 'tools.db'}", future=True)


@pytest.fixture
def db(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Engine:
    """Point ``get_sync_engine`` at the test engine and reset module state."""
    import backend.app.core.database as database_module

    reset_sync_engine()
    reset_tool_registry()
    monkeypatch.setattr(database_module, "get_sync_engine", lambda: engine)
    Base.metadata.create_all(engine)
    # Re-import so support_tools/write_tools bind the patched engine.
    import importlib

    import backend.app.tools.support_tools
    import backend.app.tools.write_tools

    importlib.reload(backend.app.tools.support_tools)
    importlib.reload(backend.app.tools.write_tools)
    yield engine
    reset_tool_registry()


@pytest.fixture
def session(db: Engine):
    with Session(db) as sess:
        yield sess


@pytest.fixture
def customer(session: Session) -> Customer:
    cust = Customer(
        external_id="ext-1",
        name="Acme Corp",
        email="ops@acme.example",
        company="Acme",
        plan_tier=PlanTier.BUSINESS,
    )
    session.add(cust)
    session.commit()
    return cust


@pytest.fixture
def ticket(session: Session, customer: Customer) -> Ticket:
    t = Ticket(
        reference="CD-9001",
        customer_id=customer.id,
        subject="Refund: charged 8 seats, uses 5",
        body="We were billed for eight seats but only use five.",
        status=TicketStatus.NEW,
    )
    session.add(t)
    session.commit()
    return t


@pytest.fixture
def workspace(session: Session, customer: Customer) -> Workspace:
    ws = Workspace(
        customer_id=customer.id,
        name="Acme Main",
        storage_used_bytes=1024,
        storage_quota_bytes=4096,
    )
    session.add(ws)
    session.commit()
    return ws


# ── P6-1 · Policy ────────────────────────────────────────────────────────────


class TestToolPolicy:
    def test_read_tools_need_no_approval(self) -> None:
        policy = ToolPolicy()
        for name in (
            "get_customer",
            "get_subscription",
            "get_ticket_history",
            "search_docs",
            "check_service_status",
        ):
            entry = policy.describe(name)
            assert entry.requires_approval is False, name
            assert entry.writes is False, name
            assert entry.known is True, name

    def test_update_ticket_needs_no_approval(self) -> None:
        entry = ToolPolicy().describe("update_ticket")
        assert entry.requires_approval is False
        assert entry.writes is True

    def test_escalation_is_never_blocked(self) -> None:
        entry = ToolPolicy().describe("create_escalation")
        assert entry.requires_approval is False

    @pytest.mark.parametrize(
        "name", ["reset_demo_setting", "create_refund_request"]
    )
    def test_consequential_tools_require_approval(self, name: str) -> None:
        entry = default_policy().describe(name, {"amount": 12.5})
        assert entry.requires_approval is True
        assert entry.writes is True

    def test_unknown_tool_requires_approval(self) -> None:
        entry = ToolPolicy().describe("delete_everything")
        assert entry.requires_approval is True
        assert entry.known is False
        assert entry.writes is True

    def test_refund_within_limit_needs_no_approval_when_configured(
        self, settings_factory
    ) -> None:
        settings = settings_factory(
            APPROVAL_REQUIRED_FOR_REFUNDS=False, MAX_REFUND_WITHOUT_APPROVAL=25.0
        )
        policy = ToolPolicy(settings)
        assert policy.describe("create_refund_request", {"amount": 10}).requires_approval is False
        assert policy.describe("create_refund_request", {"amount": 100}).requires_approval is True

    def test_policy_entry_is_frozen(self) -> None:
        entry = ToolPolicyEntry(True, True, True, "test")
        with pytest.raises(dataclasses.FrozenInstanceError):
            entry.requires_approval = False  # type: ignore[misc]


# ── P6-1 · Registry ──────────────────────────────────────────────────────────


class TestToolRegistry:
    def test_registers_and_lists(self) -> None:
        registry = ToolRegistry(policy=ToolPolicy())
        registry.register("get_customer", "look up", lambda customer_id: {})
        assert registry.names() == ["get_customer"]
        listed = registry.list_tools()
        assert listed[0]["name"] == "get_customer"
        assert listed[0]["requires_approval"] is False

    def test_unknown_tool_refused(self) -> None:
        registry = ToolRegistry(policy=ToolPolicy())
        result = asyncio.run(registry.execute("nope", {}))
        assert result.ok is False
        assert "unknown tool" in (result.error or "")

    def test_consequential_tool_refused_without_approval(self) -> None:
        registry = ToolRegistry(policy=ToolPolicy())
        registry.register("create_refund_request", "refund", lambda **kw: {})
        result = asyncio.run(
            registry.execute("create_refund_request", {"amount": 5})
        )
        assert result.ok is False
        assert "requires human approval" in (result.error or "")

    def test_approved_tool_executes(self) -> None:
        registry = ToolRegistry(policy=ToolPolicy())

        async def refund(**kw: object) -> dict:
            return {"ok": True}

        registry.register("create_refund_request", "refund", refund)
        result = asyncio.run(
            registry.execute(
                "create_refund_request", {"amount": 5}, approved=True
            )
        )
        assert result.ok is True
        assert result.data == {"ok": True}

    def test_exception_becomes_failed_result(self) -> None:
        registry = ToolRegistry(policy=ToolPolicy())

        def boom(**kw: object) -> dict:
            raise RuntimeError("database down")

        registry.register("get_customer", "look up", boom)
        result = asyncio.run(registry.execute("get_customer", {}))
        assert result.ok is False
        assert "database down" in (result.error or "")

    def test_timeout_uses_settings(self, settings_factory, monkeypatch) -> None:
        import backend.app.tools.registry as registry_module

        settings = settings_factory(TOOL_TIMEOUT_SECONDS=0.05)
        monkeypatch.setattr(registry_module, "get_settings", lambda: settings)
        registry = ToolRegistry(policy=ToolPolicy())

        async def slow(**kw: object) -> dict:
            await asyncio.sleep(5)
            return {}

        registry.register("get_customer", "look up", slow)
        result = asyncio.run(registry.execute("get_customer", {}))
        assert result.ok is False
        assert "timed out" in (result.error or "")

    def test_shared_registry_has_all_nine_tools(self) -> None:
        registry = get_tool_registry()
        assert registry.names() == sorted(
            [
                "check_service_status",
                "create_escalation",
                "create_refund_request",
                "get_customer",
                "get_subscription",
                "get_ticket_history",
                "reset_demo_setting",
                "search_docs",
                "update_ticket",
            ]
        )


# ── P6-2 · Read tools ────────────────────────────────────────────────────────


class TestReadTools:
    async def test_get_customer(self, db: Engine, customer: Customer) -> None:
        result = await get_tool_registry().execute(
            "get_customer", {"customer_id": customer.id}
        )
        assert result.ok is True
        assert result.data["name"] == "Acme Corp"

    async def test_get_subscription(
        self, db: Engine, customer: Customer, session: Session
    ) -> None:
        session.add(
            Subscription(
                customer_id=customer.id,
                plan_tier=PlanTier.BUSINESS,
                seats=8,
                monthly_price=240.0,
            )
        )
        session.commit()
        result = await get_tool_registry().execute(
            "get_subscription", {"customer_id": customer.id}
        )
        assert result.ok is True
        assert result.data["seats"] == 8

    async def test_get_ticket_history(
        self, db: Engine, ticket: Ticket
    ) -> None:
        result = await get_tool_registry().execute(
            "get_ticket_history", {"customer_id": ticket.customer_id}
        )
        assert result.ok is True
        assert result.data[0]["reference"] == "CD-9001"

    async def test_check_service_status_operational(self, db: Engine) -> None:
        result = await get_tool_registry().execute("check_service_status", {})
        assert result.ok is True
        assert result.data["status"] == "operational"

    async def test_check_service_status_degraded(
        self, db: Engine, session: Session
    ) -> None:
        from backend.app.models.entities import Incident

        session.add(
            Incident(
                title="SSO degraded",
                severity=Severity.HIGH,
                status="investigating",
                affected_products=["sso"],
            )
        )
        session.commit()
        result = await get_tool_registry().execute(
            "check_service_status", {"product": "sso"}
        )
        assert result.ok is True
        assert result.data["status"] == "degraded"
        assert len(result.data["incidents"]) == 1

    async def test_missing_customer_fails_gracefully(self, db: Engine) -> None:
        result = await get_tool_registry().execute(
            "get_customer", {"customer_id": "does-not-exist"}
        )
        assert result.ok is False
        assert "not found" in (result.error or "")


# ── P6-3 · Write tools ───────────────────────────────────────────────────────


class TestWriteTools:
    async def test_update_ticket_writes(self, db: Engine, ticket: Ticket) -> None:
        result = await get_tool_registry().execute(
            "update_ticket",
            {"ticket_id": ticket.id, "status": "in_progress", "summary": "looking into it"},
        )
        assert result.ok is True
        assert result.data["status"] == "in_progress"

    async def test_update_ticket_rejects_bad_status(
        self, db: Engine, ticket: Ticket
    ) -> None:
        result = await get_tool_registry().execute(
            "update_ticket", {"ticket_id": ticket.id, "status": "not-a-status"}
        )
        assert result.ok is False

    async def test_update_ticket_rejects_waiting_on_approval(
        self, db: Engine, ticket: Ticket
    ) -> None:
        result = await get_tool_registry().execute(
            "update_ticket",
            {"ticket_id": ticket.id, "status": "waiting_on_approval"},
        )
        assert result.ok is False

    async def test_create_escalation_needs_no_approval(
        self, db: Engine, ticket: Ticket
    ) -> None:
        result = await get_tool_registry().execute(
            "create_escalation",
            {"ticket_id": ticket.id, "team": "security", "reason": "possible breach"},
        )
        assert result.ok is True
        assert result.data["team"] == "security"

    async def test_reset_demo_setting_requires_approval(
        self, db: Engine, workspace: Workspace
    ) -> None:
        result = await get_tool_registry().execute(
            "reset_demo_setting", {"workspace_id": workspace.id}
        )
        assert result.ok is False
        assert "requires human approval" in (result.error or "")

    async def test_reset_demo_setting_approved(
        self, db: Engine, workspace: Workspace
    ) -> None:
        result = await get_tool_registry().execute(
            "reset_demo_setting", {"workspace_id": workspace.id}, approved=True
        )
        assert result.ok is True
        assert result.data["reset"] is True

    async def test_refund_without_approval_writes_nothing(
        self, db: Engine, ticket: Ticket, session: Session
    ) -> None:
        """The Phase 6 demo checkpoint: no approval → no row."""
        result = await get_tool_registry().execute(
            "create_refund_request",
            {"ticket_id": ticket.id, "amount": 30.0, "reason": "overcharge"},
        )
        assert result.ok is False
        assert "requires human approval" in (result.error or "")
        from backend.app.models.entities import ResolutionAction

        with Session(db) as check:
            assert check.query(ResolutionAction).count() == 0

    async def test_refund_with_approval_writes_request(
        self, db: Engine, ticket: Ticket, session: Session
    ) -> None:
        result = await get_tool_registry().execute(
            "create_refund_request",
            {"ticket_id": ticket.id, "amount": 30.0, "reason": "overcharge"},
            approved=True,
        )
        assert result.ok is True
        assert result.data["status"] == "pending_approval"
        from backend.app.models.entities import ResolutionAction

        with Session(db) as check:
            actions = check.query(ResolutionAction).all()
            assert len(actions) == 1
            assert actions[0].requires_approval is True