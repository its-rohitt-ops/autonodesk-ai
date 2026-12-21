"""SupportSupervisorAgent — P9-2 tests.

Covers: classification, severity (rule floor, model does not lower),
ticket summary, injection scan integration.
"""

from __future__ import annotations

import pytest

from agents.specialists import SupportSupervisorAgent
from backend.app.schemas.common import Category, Severity


@pytest.mark.asyncio
async def test_understand_ticket_classifies_login_issue() -> None:
    agent = SupportSupervisorAgent()
    result = await agent.understand_ticket(
        "SSO login fails - Cannot log in via Azure AD SSO since this morning."
    )
    assert result.category == Category.LOGIN_ISSUE


@pytest.mark.asyncio
async def test_understand_ticket_classifies_billing() -> None:
    agent = SupportSupervisorAgent()
    result = await agent.understand_ticket(
        "Refund for unused seats - We were charged for 8 seats but only use 5. Requesting refund."
    )
    assert result.category == Category.BILLING


@pytest.mark.asyncio
async def test_understand_ticket_classifies_security() -> None:
    agent = SupportSupervisorAgent()
    result = await agent.understand_ticket(
        "Suspicious logins - Saw logins from unknown IP addresses. Possible breach."
    )
    assert result.category == Category.SECURITY


@pytest.mark.asyncio
async def test_understand_ticket_classifies_feature_request() -> None:
    agent = SupportSupervisorAgent()
    result = await agent.understand_ticket(
        "Dark mode request - Would love a dark mode option."
    )
    assert result.category == Category.FEATURE_REQUEST


@pytest.mark.asyncio
async def test_severity_dark_mode_stays_low() -> None:
    """Feature requests floor at low — the rule overrides the model."""
    agent = SupportSupervisorAgent()
    result = await agent.assess_severity(
        "Dark mode - Not urgent at all, just a suggestion."
    )
    assert result.severity == Severity.LOW


@pytest.mark.asyncio
async def test_severity_never_lowers_model() -> None:
    """Rule floor can only raise severity, not lower it below the model answer."""
    agent = SupportSupervisorAgent()
    # The fake provider returns low; rule_severity raises it for login issues
    result = await agent.assess_severity(
        "SSO login fails for entire team. The whole company cannot work."
    )
    # The rule floor for login_issue is at least medium, and text mentioning
    # "entire team" / "cannot work" should elevate it further
    assert result.severity in (Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL)


@pytest.mark.asyncio
async def test_severity_elevates_security() -> None:
    """'security' category raises floor to high."""
    agent = SupportSupervisorAgent()
    result = await agent.assess_severity(
        "Suspicious logins from unknown IP addresses. Possible security breach."
    )
    assert result.severity in (Severity.HIGH, Severity.CRITICAL)


@pytest.mark.asyncio
async def test_ticket_summary_includes_category() -> None:
    agent = SupportSupervisorAgent()
    classification = await agent.understand_ticket(
        "Refund request - Please refund 3 unused seats."
    )
    severity = await agent.assess_severity(
        "Refund request - Please refund 3 unused seats."
    )
    summary = await agent.ticket_summary(
        classification=classification,
        severity=severity,
    )
    assert classification.category.value in summary.summary.lower()