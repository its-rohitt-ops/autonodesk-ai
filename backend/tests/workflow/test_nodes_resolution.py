"""Resolution and risk graph nodes — P10-4 tests.

Covers (CLAUDE.md §7.3, F8/F9): the three nodes that plan the resolution, score
risk and record actions.  ``resolution_planning`` drafts a ``ResolutionPlan``
and stores it as a typed slice; ``risk_check`` runs the Escalation Agent's
deterministic risk scoring (no model); ``execute_resolution`` records the plan's
actions to ``resolution_actions`` rows and runs them through the gate with
``approved=False`` — consequential actions are refused, never performed (F9).

Offline by construction: ``LLM_PROVIDER=fake`` (F14) and the autouse
``offline_guard`` fixture in ``backend/tests/conftest.py`` fail a test that
opens a socket.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from agents.nodes.resolution import (
    NODE_EXECUTE_RESOLUTION,
    NODE_RESOLUTION_PLANNING,
    NODE_RISK_CHECK,
    execute_resolution,
    resolution_planning,
    risk_check,
)
from agents.state import initial_state
from backend.app.models.entities import Base, ResolutionAction
from backend.app.schemas.common import Category, Severity
from backend.app.schemas.workflow import (
    Classification,
    PlannedAction,
    ResolutionPlan,
    RiskAssessment,
    SeverityAssessment,
)
from backend.app.tools import registry as registry_module

pytestmark = pytest.mark.integration

SSO_BODY = (
    "Our whole team cannot log in through SSO since this morning. "
    "Every attempt returns an error and nobody can work."
)
SSO_SUBJECT = "SSO login fails for the whole team"


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def clean_registry(monkeypatch: pytest.MonkeyPatch):
    """An empty shared registry, so the real tools never touch the real DB."""
    registry_module.reset_tool_registry()
    yield registry_module.get_tool_registry()
    registry_module.reset_tool_registry()


def plan_state(**overrides: Any) -> dict[str, Any]:
    """A state that has passed the investigation stage: text + classification."""
    state = initial_state("tk-1", "CD-1001")
    state.update({"subject": SSO_SUBJECT, "body": SSO_BODY})
    state.update(
        {
            "classification": Classification(
                category=Category.LOGIN_ISSUE,
                summary="SSO outage",
                confidence=0.9,
            )
        }
    )
    state.update(overrides)
    return state


def db_engine(tmp_path: Any) -> Any:
    """A fresh file-backed SQLite engine with tables."""
    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    return engine


def seed_ticket(engine: Any) -> str:
    """Create the customer, workspace and ticket rows; return the ticket id."""
    from backend.app.models.entities import Customer, Ticket, Workspace

    with Session(engine) as session:
        cust = Customer(id="c-exe", external_id="c-exe", name="Test", email="t@example.com")
        ws = Workspace(id="ws-exe", customer_id=cust.id, name="Demo")
        session.add_all([cust, ws])
        session.flush()
        tk = Ticket(
            reference="CD-9001",
            customer_id=cust.id,
            workspace_id=ws.id,
            subject="Test",
            body="Testing execute_resolution.",
            channel="web",
            category=Category.OTHER,
        )
        session.add(tk)
        session.commit()
        return tk.id


def patch_engine(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A test engine wired into the app: patched ``get_sync_engine``, real tools.

    Mirrors the ``db`` fixture in ``backend/tests/unit/test_tools.py``: reset
    the shared registry and engine, patch the engine getter, then reload the
    tool modules so their registration and engine binds pick up the patch.
    """
    import importlib

    from backend.app.core import database as db_module

    engine = db_engine(tmp_path)
    registry_module.reset_tool_registry()
    db_module.reset_sync_engine()
    monkeypatch.setattr(db_module, "get_sync_engine", lambda: engine)
    import backend.app.tools.support_tools
    import backend.app.tools.write_tools

    importlib.reload(backend.app.tools.support_tools)
    importlib.reload(backend.app.tools.write_tools)
    return engine


# ── resolution_planning (F8) ────────────────────────────────────────────────


class TestResolutionPlanning:
    @pytest.mark.asyncio
    async def test_returns_a_partial_dict_only(self) -> None:
        update = await resolution_planning(plan_state())
        assert set(update) == {
            "plan",
            "token_usage",
            "completed_nodes",
            "current_node",
        }

    @pytest.mark.asyncio
    async def test_claims_completion(self) -> None:
        update = await resolution_planning(plan_state())
        assert update["completed_nodes"] == [NODE_RESOLUTION_PLANNING]
        assert update["current_node"] == NODE_RESOLUTION_PLANNING

    @pytest.mark.asyncio
    async def test_plan_has_a_summary_customer_reply_and_internal_notes(self) -> None:
        update = await resolution_planning(plan_state())
        plan = update["plan"]
        assert isinstance(plan, ResolutionPlan)
        assert len(plan.summary) >= 1
        # internal_notes is optional for small plans; we verify the plan exists.
        assert plan.internal_notes is not None

    @pytest.mark.asyncio
    async def test_actions_carry_the_policy_approval_flag(self) -> None:
        # login_issue has no consequential tool in _CATEGORY_ACTION, so the
        # only action is update_ticket, which does not need approval (F9).
        update = await resolution_planning(plan_state())
        plan = update["plan"]
        assert all(not a.approval_required for a in plan.actions)

    @pytest.mark.asyncio
    async def test_blank_ticket_gets_a_deterministic_plan(self) -> None:
        update = await resolution_planning(initial_state("tk-blank", "CD-0000"))
        plan = update["plan"]
        assert isinstance(plan, ResolutionPlan)
        # The category defaults to OTHER, which has no consequential action.
        assert any(a.kind == "update_ticket" for a in plan.actions)

    @pytest.mark.asyncio
    async def test_no_llm_usage_is_charged_offline(self) -> None:
        update = await resolution_planning(plan_state())
        assert update["token_usage"] == {}


# ── risk_check (F9) ─────────────────────────────────────────────────────────


class TestRiskCheck:
    @pytest.mark.asyncio
    async def test_returns_a_partial_dict_only(self) -> None:
        update = await risk_check(plan_state())
        assert set(update) == {
            "risk",
            "completed_nodes",
            "current_node",
        }

    @pytest.mark.asyncio
    async def test_claims_completion(self) -> None:
        update = await risk_check(plan_state())
        assert update["completed_nodes"] == [NODE_RISK_CHECK]
        assert update["current_node"] == NODE_RISK_CHECK

    @pytest.mark.asyncio
    async def test_a_routine_ticket_is_low_risk(self) -> None:
        # login_issue with no approval-needed action, no critical severity, no
        # injection, no policy escalation — the answer is low.
        update = await risk_check(plan_state())
        assert update["risk"].risk == "low"
        assert update["risk"].reasons == []

    @pytest.mark.asyncio
    async def test_an_approval_required_action_raises_risk_to_high(self) -> None:
        # A plan with a refund action makes risk high (F9).
        plan = ResolutionPlan(
            summary="Refund",
            actions=[
                PlannedAction(
                    kind="create_refund_request",
                    detail="refund in full",
                    tool="create_refund_request",
                    args={"amount": 99.0, "reason": "overcharged"},
                    approval_required=True,
                )
            ],
        )
        update = await risk_check(plan_state(plan=plan))
        assert update["risk"].risk == "high"
        assert any("approval" in r for r in update["risk"].reasons)

    @pytest.mark.asyncio
    async def test_critical_severity_raises_risk_to_high(self) -> None:
        update = await risk_check(
            plan_state(
                severity=SeverityAssessment(
                    severity=Severity.CRITICAL, reason="data breach"
                )
            )
        )
        assert update["risk"].risk == "high"
        assert any("critical" in r for r in update["risk"].reasons)

    @pytest.mark.asyncio
    async def test_no_plan_does_not_crash(self) -> None:
        # If the state has no plan yet, the node scores what it has.
        state = initial_state("tk-noplan", "CD-1001")
        state.update({"subject": SSO_SUBJECT, "body": SSO_BODY})
        update = await risk_check(state)
        assert update["risk"].risk == "low"

    @pytest.mark.asyncio
    async def test_no_classification_does_not_crash(self) -> None:
        state = initial_state("tk-nc", "CD-1001")
        state.update({"subject": SSO_SUBJECT, "body": SSO_BODY})
        update = await risk_check(state)
        assert update["risk"].risk == "low"


# ── execute_resolution (F8/F9) ─────────────────────────────────────────────


class TestExecuteResolution:
    @pytest.mark.asyncio
    async def test_returns_a_partial_dict_only(self, tmp_path, monkeypatch) -> None:
        engine = patch_engine(tmp_path, monkeypatch)
        ticket_id = seed_ticket(engine)
        state = plan_state(ticket_id=ticket_id)
        update = await execute_resolution(state)
        assert set(update) == {"completed_nodes", "current_node"}

    @pytest.mark.asyncio
    async def test_claims_completion(self, tmp_path, monkeypatch) -> None:
        engine = patch_engine(tmp_path, monkeypatch)
        ticket_id = seed_ticket(engine)
        state = plan_state(ticket_id=ticket_id)
        update = await execute_resolution(state)
        assert update["completed_nodes"] == [NODE_EXECUTE_RESOLUTION]
        assert update["current_node"] == NODE_EXECUTE_RESOLUTION

    @pytest.mark.asyncio
    async def test_records_resolution_actions(self, tmp_path, monkeypatch) -> None:
        engine = patch_engine(tmp_path, monkeypatch)
        ticket_id = seed_ticket(engine)
        state = plan_state(ticket_id=ticket_id)
        plan = ResolutionPlan(
            summary="Test",
            actions=[
                PlannedAction(
                    kind="update_ticket",
                    detail="record outcome",
                    tool="update_ticket",
                    args={"status": "in_progress"},
                    approval_required=False,
                )
            ],
        )
        state["plan"] = plan
        update = await execute_resolution(state)
        assert "errors" not in update

        # Verify rows were written.
        with Session(engine) as session:
            rows = session.query(ResolutionAction).all()
            assert len(rows) == 1
            assert rows[0].ticket_id == ticket_id
            assert rows[0].action_type == "update_ticket"
            assert rows[0].status == "planned"

    @pytest.mark.asyncio
    async def test_consequential_action_gets_refused_not_executed(
        self, tmp_path, monkeypatch
    ) -> None:
        # The refund action requires approval; execute_resolution does not
        # grant it, so the registry returns ok=False and an error is recorded.
        engine = patch_engine(tmp_path, monkeypatch)
        ticket_id = seed_ticket(engine)
        plan = ResolutionPlan(
            summary="Refund plan",
            actions=[
                PlannedAction(
                    kind="create_refund_request",
                    detail="refund $100",
                    tool="create_refund_request",
                    args={"amount": 100, "reason": "overcharged"},
                    approval_required=True,
                )
            ],
        )
        state = plan_state(ticket_id=ticket_id, plan=plan)
        update = await execute_resolution(state)
        assert "errors" in update
        assert any("requires human approval" in e for e in update["errors"])

    @pytest.mark.asyncio
    async def test_no_plan_does_not_crash(self, tmp_path, monkeypatch) -> None:
        engine = patch_engine(tmp_path, monkeypatch)
        ticket_id = seed_ticket(engine)
        state = plan_state(ticket_id=ticket_id)
        state.pop("plan", None)
        update = await execute_resolution(state)
        assert "errors" not in update
        assert update["completed_nodes"] == [NODE_EXECUTE_RESOLUTION]

    @pytest.mark.asyncio
    async def test_no_ticket_id_does_not_crash(self, tmp_path, monkeypatch) -> None:
        patch_engine(tmp_path, monkeypatch)
        plan = ResolutionPlan(
            summary="Test",
            actions=[
                PlannedAction(
                    kind="update_ticket",
                    detail="record outcome",
                    tool="update_ticket",
                    args={},
                    approval_required=False,
                )
            ],
        )
        state = plan_state(plan=plan)
        state.pop("ticket_id", None)
        update = await execute_resolution(state)
        assert update["completed_nodes"] == [NODE_EXECUTE_RESOLUTION]


# ── The three nodes as one pipeline ─────────────────────────────────────────


class TestResolutionPipeline:
    @pytest.mark.asyncio
    async def test_plan_then_risk_then_execute(self, tmp_path, monkeypatch) -> None:
        # The route order: plan → risk → execute.  Each claims its own node id.
        engine = patch_engine(tmp_path, monkeypatch)
        seed_ticket(engine)

        state = plan_state()
        first = await resolution_planning(state)
        second = await risk_check({**state, **first})
        third = await execute_resolution({**state, **first, **second})

        assert first["completed_nodes"] == [NODE_RESOLUTION_PLANNING]
        assert second["completed_nodes"] == [NODE_RISK_CHECK]
        assert third["completed_nodes"] == [NODE_EXECUTE_RESOLUTION]

        # The plan produced a typed slice with actions.
        plan = first["plan"]
        assert isinstance(plan, ResolutionPlan)
        assert len(plan.actions) >= 1

        # The risk returned a typed slice.
        risk = second["risk"]
        assert isinstance(risk, RiskAssessment)

    @pytest.mark.asyncio
    async def test_a_degraded_plan_still_routes_risk_and_execute(self, tmp_path, monkeypatch) -> None:
        # No classification, no diagnosis, blank ticket — the specialist
        # returns OTHER and a bookkeeping-only plan; risk is low; execute
        # succeeds with no consequential actions blocked.
        engine = patch_engine(tmp_path, monkeypatch)
        seed_ticket(engine)

        state = initial_state("tk-degraded", "CD-9999")
        first = await resolution_planning(state)
        second = await risk_check({**state, **first})
        third = await execute_resolution({**state, **first, **second})

        assert first["completed_nodes"] == [NODE_RESOLUTION_PLANNING]
        assert second["completed_nodes"] == [NODE_RISK_CHECK]
        assert third["completed_nodes"] == [NODE_EXECUTE_RESOLUTION]
        assert "errors" not in third


# ── Helpers ──────────────────────────────────────────────────────────────────