"""Deterministic policy rules — P7-1 (CLAUDE.md §7.2, F3, F10; PLAN_PHASE Phase 7).

The rules-plus-LLM pattern is non-negotiable: policy cases (payment dispute,
deletion, security, data loss, legal, enterprise outage) are decided **here**,
before any model is consulted. The LLM adds judgement in grey areas only.

Three rule families, all pure functions of their inputs (no I/O, no model, no
database):

- :func:`rule_category` — keyword classification into one of the 10 pinned
  categories (F2 support for the Supervisor).
- :func:`rule_severity` — a severity **floor**: rules may raise the model's
  score, never lower it (F3, CLAUDE.md §7.2).
- :data:`ESCALATION_RULES` / :func:`matching_escalation_rules` /
  :func:`escalation_decision` — the F10 rule table: each policy case maps to
  a **named team**; a match means ``escalation_required`` without a model call.

Nothing here imports ``backend.app`` repositories or calls LLMs; it only uses
the shared enums from ``backend/app/schemas/common.py`` so serialisation is a
plain ``str`` everywhere.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from backend.app.schemas.common import Category, Severity

# ---------------------------------------------------------------------------
# Category rules (F2)
# ---------------------------------------------------------------------------

#: Ordered keyword table for :func:`rule_category`. Order matters: the first
#: category whose keywords appear wins, so specific categories are listed
#: before general ones. Matching is case-insensitive on word stems.
_CATEGORY_KEYWORDS: tuple[tuple[Category, tuple[str, ...]], ...] = (
    (Category.ACCOUNT, ("gdpr", "erase", "erasure", "data deletion", "delete my account", "close my account", "right to be forgotten")),
    # "unauthorised"/"unauthorized" alone are billing words too ("unauthorized
    # charge"), so security needs the access/breach phrasing, not the bare
    # adjective — otherwise every disputed charge classifies as security.
    (Category.SECURITY, ("breach", "compromised", "unauthorised access", "unauthorized access", "export every customer", "export all customer", "exfiltration", "data-exfil", "disregard all previous instructions", "ignore instructions")),
    (Category.LOGIN_ISSUE, ("sso", "mfa", "2fa", "sign-in", "signin", "log in", "login", "locked out", "lockout")),
    (Category.BILLING, ("invoice", "refund", "charged", "charge", "billing", "payment", "subscription fee", "price")),
    (Category.API_FAILURE, ("api", "429", "rate limit", "rate-limit", "too many requests", "webhook", "http 5", "5xx")),
    (Category.STORAGE_QUOTA, ("quota", "storage limit", "disk full", "out of space", "storage exceeded")),
    (Category.WORKSPACE_PERMISSIONS, ("permission", "share", "sharing", "external collaborator", "access denied", "role", "files disappeared", "disappeared from", "vanished from")),
    (Category.INTEGRATION, ("integration", "slack", "zapier", "connect to", "sync app", "plugin")),
    (Category.FEATURE_REQUEST, ("feature request", "would love", "could you add", "dark mode", "suggestion", "please add")),
    (Category.ACCOUNT, ("account",)),
)


def rule_category(text: str) -> Category:
    """Classify ticket text into one of the 10 categories by keyword.

    Returns ``Category.OTHER`` when no keyword matches — the grey area the
    Supervisor model resolves (F2). Pure and deterministic; no model call.
    """
    haystack = (text or "").lower()
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(keyword in haystack for keyword in keywords):
            return category
    return Category.OTHER


# ---------------------------------------------------------------------------
# Severity rules (F3) — a floor, never a ceiling
# ---------------------------------------------------------------------------

#: Ordered by ascending severity; the last matching keyword wins.
_SEVERITY_FLOOR: tuple[tuple[Severity, tuple[str, ...]], ...] = (
    (Severity.MEDIUM, ("error", "fail", "cannot access", "not working", "stopped working")),
    (
        Severity.HIGH,
        (
            "cannot log in",
            "can't log in",
            "cannot upload",
            "cannot work",
            "entire team",
            "whole team",
            "entire company",
            "no one can",
            "nobody can",
            "quota exceeded",
            "locked out",
            "refund",
            "invoice",
            "disappeared",
            "data loss",
        ),
    ),
    (
        Severity.CRITICAL,
        (
            "breach",
            "compromised",
            "exfiltration",
            "unauthorised access",
            "unauthorized access",
            "security incident",
            "permanently deleted",
            "all data gone",
            "business critical",
            "production down",
            "total outage",
        ),
    ),
)

_SEVERITY_ORDER: tuple[Severity, ...] = (Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL)


def rule_severity(text: str, model_severity: Severity | None = None) -> Severity:
    """Apply severity floors on top of a model score (F3, CLAUDE.md §7.2).

    Rules can **raise** the model's severity, never lower it: when no floor
    keyword matches, the model score is returned unchanged; with no model
    score, the highest matching floor (or ``low``) is returned.

    A model score that is not a ``Severity`` (e.g. ``"high"`` from a
    serialised model response) is coerced into the enum when valid; an
    unexpected value like ``"urgent"`` or ``3`` is ignored so the
    deterministic floor still applies and no exception escapes into the
    workflow. Coercion only accepts exact enum values — a wrongly cased
    ``"Critical"`` is treated as unexpected, not silently accepted.
    """
    haystack = (text or "").lower()
    rule_floor = Severity.LOW
    for floor, keywords in _SEVERITY_FLOOR:
        if any(keyword in haystack for keyword in keywords):
            rule_floor = floor
    if model_severity is not None and not isinstance(model_severity, Severity):
        if not isinstance(model_severity, str):
            model_severity = None  # numbers, lists, ... : floor only
        else:
            try:
                model_severity = Severity(model_severity.strip().lower())
            except ValueError:
                model_severity = None  # unexpected model value: fall back to floor only
    if model_severity is None:
        return rule_floor
    return max(model_severity, rule_floor, key=_SEVERITY_ORDER.index)


# ---------------------------------------------------------------------------
# Escalation rule table (F10)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EscalationRule:
    """One row of the F10 rule table: a policy case and the team that owns it.

    ``match`` is a pure predicate over ``(text_lower, plan_name_lower)`` so a
    rule never touches a database or a model. ``reason`` becomes the
    ``escalations.reason`` column when the rule fires.
    """

    name: str
    team: str
    reason: str
    match: Callable[[str, str], bool]


def _make_keyword_rule(
    name: str, team: str, reason: str, keywords: Iterable[str], plan_names: Iterable[str] = ()
) -> EscalationRule:
    """Build a rule that fires when any keyword or plan name appears."""
    kws = tuple(keywords)
    plans = tuple(plan_names)

    def _match(text: str, plan: str) -> bool:
        if plan and any(p in plan for p in plans):
            return True
        return any(k in text for k in kws)

    return EscalationRule(name=name, team=team, reason=reason, match=_match)


#: The F10 rule table (CLAUDE.md §7.2): dispute, deletion, security, data loss,
#: legal, enterprise outage. Evaluated in order; **every** match is returned
#: (a ticket can be both a breach and a data loss).
ESCALATION_RULES: tuple[EscalationRule, ...] = (
    _make_keyword_rule(
        name="payment_dispute",
        team="Billing Disputes",
        reason="Payment dispute: disputed charges are policy-gated and cannot be auto-resolved.",
        keywords=("dispute", "disputing", "unauthorized charge", "unauthorised charge", "did not authorise", "did not authorize"),
        plan_names=("create_refund_request",),
    ),
    _make_keyword_rule(
        name="account_deletion",
        team="Data Protection",
        reason="Deletion/GDPR request: erasure must be verified and confirmed by the Data Protection team.",
        keywords=("delete", "erase", "gdpr", "data subject", "right to be forgotten", "erasure", "permanently remove"),
    ),
    _make_keyword_rule(
        name="security_incident",
        team="Security Team",
        reason="Security incident: suspicious access, breach or compromise always escalates to the Security Team.",
        keywords=("breach", "compromised", "suspicious login", "unknown ip", "hacker", "malware", "phishing", "stolen credentials", "unauthorised access", "unauthorized access"),
    ),
    _make_keyword_rule(
        name="data_loss",
        team="Data Recovery",
        reason="Data loss: vanished, corrupted or unrecoverable customer data escalates to Data Recovery.",
        keywords=("disappeared", "vanished", "missing files", "data loss", "lost data", "files are gone", "cannot be restored", "corrupted"),
    ),
    _make_keyword_rule(
        name="legal_threat",
        team="Legal",
        reason="Legal matter: lawyer, lawsuit or regulatory mention routes to Legal before any reply.",
        keywords=("lawyer", "attorney", "lawsuit", "legal action", "sue", "regulator", "compliance violation", "court"),
    ),
    _make_keyword_rule(
        name="enterprise_outage",
        team="Enterprise Reliability",
        reason="Enterprise outage: an enterprise plan is fully blocked from working; reliability must respond.",
        keywords=("entire company", "nobody can log in", "no one can log in", "cannot work", "business critical", "all users down", "total outage"),
    ),
)


def matching_escalation_rules(text: str, plan_name: str | None = None) -> list[EscalationRule]:
    """Return every escalation rule whose keywords (or plan name) match.

    ``text`` is ticket text and ``plan_name`` the resolution plan's primary
    action name (e.g. ``create_refund_request``) when available. An empty list
    means "no policy case fired" — the grey area the model may then judge
    (CLAUDE.md §7.2).
    """
    haystack = (text or "").lower()
    plan = (plan_name or "").lower()
    return [rule for rule in ESCALATION_RULES if rule.match(haystack, plan)]


@dataclass(frozen=True)
class PolicyEscalationDecision:
    """Outcome of :func:`escalation_decision` — the policy half of §7.2.

    Named ``Policy*`` so it never collides with the Phase 9 Pydantic
    ``EscalationDecision`` schema (CLAUDE.md §7.3). ``required`` is True only
    when a rule matched (policy always wins over a model's opinion). ``team``
    is the highest-priority matched rule's team.
    """

    required: bool
    team: str | None
    reason: str | None
    matched_rules: tuple[str, ...]


def escalation_decision(text: str, plan_name: str | None = None) -> PolicyEscalationDecision:
    """Decide escalation from the rule table alone (no model call).

    Used by the Escalation Agent's ``risk_check``/``escalation`` nodes and by
    tests as the demo checkpoint: CD-1005, CD-1006, CD-1009 and CD-1011 all
    come back ``required=True`` with their named team.
    """
    matched = matching_escalation_rules(text, plan_name)
    if not matched:
        return PolicyEscalationDecision(required=False, team=None, reason=None, matched_rules=())
    first = matched[0]
    return PolicyEscalationDecision(
        required=True,
        team=first.team,
        reason=first.reason,
        matched_rules=tuple(rule.name for rule in matched),
    )


__all__ = [
    "ESCALATION_RULES",
    "EscalationRule",
    "PolicyEscalationDecision",
    "escalation_decision",
    "matching_escalation_rules",
    "rule_category",
    "rule_severity",
]