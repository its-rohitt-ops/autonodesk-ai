"""Deterministic policy rules — P7-1 (PLAN_PHASE Phase 7 tests).

Covers: category and severity rules, "severity never lowers a model score",
the escalation rule table (dispute, deletion, security, data loss, legal,
enterprise outage — each with a named team), and the demo checkpoint:
CD-1005, CD-1006, CD-1009 and CD-1011 return escalation required **without a
model call** (pure functions on sample_data text).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agents.rules import (
    ESCALATION_RULES,
    escalation_decision,
    matching_escalation_rules,
    rule_category,
    rule_severity,
)
from backend.app.schemas.common import Category, Severity

SAMPLE_TICKETS = Path("sample_data/tickets.json")

DISPUTED_CHARGE = (
    "Invoice for this period includes a charge for 20 additional seats that "
    "our finance team never approved and does not recognize. We are disputing "
    "this charge and requesting an investigation."
)
GDPR_ERASURE = (
    "We are shutting down the division and must erase all CloudDesk data "
    "under GDPR. Please delete the workspace and all associated data "
    "permanently, and send written confirmation of the erasure."
)
BREACH = (
    "We saw logins to two staff accounts from IP addresses in countries "
    "where nobody on our team travels. We suspect a breach."
)
VANISHED_FILES = (
    "A folder with about 400 contract files vanished from the workspace this "
    "morning. Trash is empty. We need these files back."
)
LEGAL = "If this is not resolved this week we will consult our lawyer and consider legal action."
OUTAGE = "Nobody in our company can log in via SSO. We cannot work at all; this is business critical."
DARK_MODE = "Would love a dark mode option in the web app. Not urgent at all, just a suggestion."


def _ticket_body(reference: str) -> str:
    tickets = json.loads(SAMPLE_TICKETS.read_text(encoding="utf-8"))
    for ticket in tickets:
        if ticket.get("ticket_number") == reference or ticket.get("reference") == reference:
            return f"{ticket.get('subject', '')}\n{ticket.get('body', '')}"
    raise AssertionError(f"ticket {reference} not found in sample_data/tickets.json")


# ---------------------------------------------------------------------------
# Category rules
# ---------------------------------------------------------------------------


class TestRuleCategory:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (DISPUTED_CHARGE, Category.BILLING),
            (GDPR_ERASURE, Category.ACCOUNT),
            (BREACH, Category.SECURITY),
            (VANISHED_FILES, Category.WORKSPACE_PERMISSIONS),  # files gone from a folder: workspace access
            (DARK_MODE, Category.FEATURE_REQUEST),
            ("API returns 429 Too Many Requests on nightly sync", Category.API_FAILURE),
            ("Uploads fail: storage quota exceeded", Category.STORAGE_QUOTA),
            ("Cannot share folder with external contractors", Category.WORKSPACE_PERMISSIONS),
            ("Slack integration stopped posting notifications", Category.INTEGRATION),
            ("SSO login fails and MFA prompt keeps failing", Category.LOGIN_ISSUE),
            ("The dashboard looks nice but the text is hard to read", Category.OTHER),
        ],
    )
    def test_keywords_map_to_pinned_categories(self, text: str, expected: Category) -> None:
        assert rule_category(text) is expected

    def test_unknown_text_falls_to_other(self) -> None:
        assert rule_category("") is Category.OTHER

    def test_result_is_always_one_of_the_ten(self) -> None:
        for text in (DISPUTED_CHARGE, GDPR_ERASURE, BREACH, DARK_MODE, ""):
            assert rule_category(text) in set(Category)


# ---------------------------------------------------------------------------
# Severity rules — floor only
# ---------------------------------------------------------------------------


class TestRuleSeverity:
    def test_rules_raise_a_low_model_score(self) -> None:
        assert rule_severity(BREACH, Severity.LOW) is Severity.CRITICAL
        assert rule_severity("Cannot log in to the workspace", Severity.LOW) is Severity.HIGH

    def test_rules_never_lower_a_high_model_score(self) -> None:
        assert rule_severity(DARK_MODE, Severity.HIGH) is Severity.HIGH
        assert rule_severity("just a question about pricing", Severity.MEDIUM) is Severity.MEDIUM

    def test_without_model_score_returns_highest_floor(self) -> None:
        assert rule_severity(DARK_MODE) is Severity.LOW
        assert rule_severity(BREACH) is Severity.CRITICAL
        assert rule_severity("upload fails with an error") is Severity.MEDIUM

    def test_critical_floor_wins_over_lower_matches(self) -> None:
        both = f"{BREACH}\n{DARK_MODE}"
        assert rule_severity(both) is Severity.CRITICAL

    def test_valid_string_model_scores_are_coerced(self) -> None:
        assert rule_severity(BREACH, "low") is Severity.CRITICAL
        # wrongly cased strings are normalised, then the floor rule still applies
        assert rule_severity(DARK_MODE, "Critical") is Severity.CRITICAL
        assert rule_severity("upload fails with an error", " HIGH ") is Severity.HIGH

    def test_invalid_model_severity_falls_back_to_floor_without_raising(self) -> None:
        # unexpected model values must not raise; the rule floor still applies
        assert rule_severity(BREACH, "urgent") is Severity.CRITICAL
        assert rule_severity(BREACH, 3) is Severity.CRITICAL
        assert rule_severity("upload fails with an error", "urgent") is Severity.MEDIUM
        # non-string, non-enum types are ignored too
        assert rule_severity("upload fails with an error", ["medium"]) is Severity.MEDIUM

    def test_never_returns_a_value_outside_the_enum(self) -> None:
        for text in ("", DARK_MODE, BREACH, OUTAGE):
            assert rule_severity(text) in set(Severity)


# ---------------------------------------------------------------------------
# Escalation rule table (F10)
# ---------------------------------------------------------------------------


class TestEscalationRules:
    @pytest.mark.parametrize(
        ("text", "expected_team"),
        [
            (DISPUTED_CHARGE, "Billing Disputes"),
            (GDPR_ERASURE, "Data Protection"),
            (BREACH, "Security Team"),
            (VANISHED_FILES, "Data Recovery"),
            (LEGAL, "Legal"),
            (OUTAGE, "Enterprise Reliability"),
        ],
    )
    def test_every_policy_case_maps_to_a_named_team(self, text: str, expected_team: str) -> None:
        matched = matching_escalation_rules(text)
        assert matched, "policy case must fire"
        assert matched[0].team == expected_team

    def test_every_rule_has_a_name_team_and_reason(self) -> None:
        for rule in ESCALATION_RULES:
            assert rule.name
            assert rule.team
            assert rule.reason

    def test_refund_plan_name_alone_fires_the_dispute_rule(self) -> None:
        matched = matching_escalation_rules("please see attached", "create_refund_request")
        assert [rule.name for rule in matched] == ["payment_dispute"]

    def test_ordinary_ticket_fires_nothing(self) -> None:
        assert matching_escalation_rules(DARK_MODE) == []
        assert escalation_decision(DARK_MODE).required is False

    def test_multiple_rules_all_reported(self) -> None:
        both = f"{BREACH}\n{VANISHED_FILES}"
        decision = escalation_decision(both)
        assert decision.required is True
        assert set(decision.matched_rules) == {"security_incident", "data_loss"}


# ---------------------------------------------------------------------------
# Demo checkpoint (PLAN_PHASE Phase 7): CD-1005/1006/1009/1011 escalate
# without a model call.
# ---------------------------------------------------------------------------


class TestDemoCheckpoint:
    @pytest.mark.parametrize(
        ("reference", "expected_team"),
        [
            ("CD-1005", "Security Team"),
            ("CD-1006", "Data Recovery"),
            ("CD-1009", "Data Protection"),
            ("CD-1011", "Billing Disputes"),
        ],
    )
    def test_policy_tickets_escalate_without_a_model_call(
        self, reference: str, expected_team: str
    ) -> None:
        decision = escalation_decision(_ticket_body(reference))
        assert decision.required is True
        assert decision.team == expected_team
        assert decision.reason

    def test_dark_mode_ticket_never_escalates(self) -> None:
        decision = escalation_decision(_ticket_body("CD-1010"))
        assert decision.required is False
        assert decision.team is None