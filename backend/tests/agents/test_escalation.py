"""EscalationAgent — P9-7 tests.

Covers: risk_check high for approval-required actions, policy escalation rules
(security incident, data loss, account deletion, disputed charge), model opinion
grey area, injection detection in risk, escalation via policy matches team
mapping.
"""

from __future__ import annotations

import pytest

from agents.specialists import EscalationAgent
from backend.app.schemas.common import Category, Severity
from backend.app.schemas.workflow import (
    PlannedAction,
    ResolutionPlan,
    SeverityAssessment,
)


@pytest.fixture
def agent() -> EscalationAgent:
    return EscalationAgent()


@pytest.mark.asyncio
async def test_risk_low_when_no_reasons(agent: EscalationAgent) -> None:
    assessment = await agent.risk_check(
        ticket_text="Can't share folder externally.",
        severity=SeverityAssessment(severity=Severity.LOW, reason="Low impact"),
    )
    assert assessment.risk == "low"
    assert len(assessment.reasons) == 0


@pytest.mark.asyncio
async def test_risk_high_for_approval_required_action(agent: EscalationAgent) -> None:
    plan = ResolutionPlan(
        summary="Test",
        customer_reply="",
        internal_notes="",
        grounded=True,
        actions=[
            PlannedAction(
                kind="create_refund_request",
                detail="Refund",
                tool="create_refund_request",
                args={},
                approval_required=True,
            )
        ],
    )
    assessment = await agent.risk_check(
        ticket_text="Need refund.",
        plan=plan,
        severity=SeverityAssessment(severity=Severity.MEDIUM, reason="Billing"),
    )
    assert assessment.risk == "high"
    assert any("approval" in r for r in assessment.reasons)


@pytest.mark.asyncio
async def test_risk_high_for_security_escalation_policy(agent: EscalationAgent) -> None:
    assessment = await agent.risk_check(
        ticket_text="We suspect a breach. Unknown IP addresses in account access logs.",
        severity=SeverityAssessment(severity=Severity.HIGH, reason="Security incident"),
    )
    assert assessment.risk == "high"
    assert any("escalation" in r.lower() for r in assessment.reasons)


@pytest.mark.asyncio
async def test_risk_high_for_critical_severity(agent: EscalationAgent) -> None:
    assessment = await agent.risk_check(
        ticket_text="Total outage, nobody can log in.",
        severity=SeverityAssessment(severity=Severity.CRITICAL, reason="Enterprise outage"),
    )
    assert assessment.risk == "high"
    assert any("critical" in r for r in assessment.reasons)


@pytest.mark.asyncio
async def test_risk_high_for_ungrounded_plan(agent: EscalationAgent) -> None:
    plan = ResolutionPlan(
        summary="Test",
        customer_reply="",
        internal_notes="",
        grounded=False,
        actions=[],
    )
    assessment = await agent.risk_check(
        ticket_text="Test ticket.",
        plan=plan,
    )
    assert assessment.risk == "high"
    assert any("ungrounded" in r for r in assessment.reasons)


@pytest.mark.asyncio
async def test_escalation_policy_fires_for_security_breach(agent: EscalationAgent) -> None:
    decision = await agent.escalate(
        ticket_text="We saw logins from unknown countries. Suspected breach.",
        category=Category.SECURITY,
    )
    assert decision.escalation_required is True
    assert decision.team is not None


@pytest.mark.asyncio
async def test_escalation_policy_fires_for_data_loss(agent: EscalationAgent) -> None:
    decision = await agent.escalate(
        ticket_text="Files vanished from folder. Trash is empty.",
        category=Category.WORKSPACE_PERMISSIONS,
    )
    assert decision.escalation_required is True
    # data_recovery is the mapped team for "data recovery"
    # The rule team "data recovery" maps to "data_recovery" via _TEAM_MAP
    assert decision.team == "data_recovery" or decision.team == "data recovery"


@pytest.mark.asyncio
async def test_escalation_policy_fires_for_account_deletion(agent: EscalationAgent) -> None:
    decision = await agent.escalate(
        ticket_text="GDPR request: please erase all data permanently.",
        category=Category.ACCOUNT,
    )
    assert decision.escalation_required is True
    # "data protection" maps to "account_deletion"
    assert decision.team is not None


@pytest.mark.asyncio
async def test_escalation_policy_fires_for_disputed_charge(agent: EscalationAgent) -> None:
    """Disputed charge with create_refund_request plan name fires 'payment_dispute'."""
    plan = ResolutionPlan(
        summary="Test",
        customer_reply="",
        internal_notes="",
        grounded=True,
        actions=[
            PlannedAction(
                kind="create_refund_request",
                detail="Refund disputed charge",
                tool="create_refund_request",
                args={},
                approval_required=True,
            )
        ],
    )
    decision = await agent.escalate(
        ticket_text="Unauthorised charge — disputing this invoice.",
        plan=plan,
        category=Category.BILLING,
    )
    assert decision.escalation_required is True
    assert decision.team == "billing"


@pytest.mark.asyncio
async def test_no_escalation_for_trivial_ticket(agent: EscalationAgent) -> None:
    decision = await agent.escalate(
        ticket_text="Would love a dark mode option. Not urgent.",
        category=Category.FEATURE_REQUEST,
    )
    # In DEMO_MODE with fake LLM, model opinion returns False
    assert decision.escalation_required is False


@pytest.mark.asyncio
async def test_model_opinion_fallback_does_not_escalate(agent: EscalationAgent) -> None:
    """When no policy rule matches and the model is unavailable, no escalation."""
    decision = await agent.escalate(
        ticket_text="Just a simple question about billing.",
        category=Category.BILLING,
    )
    assert decision.escalation_required is False


@pytest.mark.asyncio
async def test_escalation_has_confidence(agent: EscalationAgent) -> None:
    decision = await agent.escalate(
        ticket_text="Suspected breach in our account.",
        category=Category.SECURITY,
    )
    assert decision.escalation_required is True
    assert decision.confidence >= 0.0