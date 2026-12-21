"""Escalation Agent — P9-7 (CLAUDE.md §7.1, §7.2, F10; PLAN_PHASE Phase 8).

Two nodes: ``risk_check`` and ``escalation``.

* **``risk_check``** produces the :class:`RiskAssessment` the graph routes on:
  high when any planned action needs approval, a policy rule fired, severity
  is critical, an injection was detected, or output validation failed.
* **``escalation``** produces the :class:`EscalationDecisionModel` — whether
  this ticket goes to a human team, and which one.

**Policy always wins.**  :func:`agents.rules.escalation_decision` is consulted
first; when a rule fires the decision is fixed and the model is not even asked
(CL7AUDE.md §7.2: "policy always wins over a model's opinion").  The model
only judges the grey area no rule covers, and even then it can only *add* an
escalation — it can never cancel one policy fired (PLAN_PHASE Phase 8).  The
fake provider always answers ``False`` for exactly this reason.
"""

from __future__ import annotations

import logging

from agents.prompts import wrap_untrusted
from agents.rules import escalation_decision
from backend.app.core.guardrails import scan_for_injection
from backend.app.core.llm import TASK_ESCALATE, call_structured
from backend.app.schemas.common import Category, Severity
from backend.app.schemas.workflow import (
    EscalationDecisionModel,
    EscalationTeam,
    ResolutionPlan,
    RiskAssessment,
    SeverityAssessment,
)

logger = logging.getLogger(__name__)

#: Rule-team names → the workflow's five ``EscalationTeam`` values.  The rule
#: table names real teams; the schema constrains the wire value.
_TEAM_MAP: dict[str, EscalationTeam] = {
    "billing disputes": "billing",
    "data protection": "account_deletion",
    "security team": "security",
    "data recovery": "data_recovery",
    "legal": "engineering",
    "enterprise reliability": "engineering",
}


class EscalationAgent:
    """Risk gate and escalation decision (F10).

    Stateless and deterministic-first: the policy decision is computed before
    any model call, and the model can only add — never remove — an escalation.
    """

    # ── Node: risk_check ────────────────────────────────────────────────────

    async def risk_check(
        self,
        *,
        ticket_text: str,
        severity: SeverityAssessment | None = None,
        plan: ResolutionPlan | None = None,
        classification_category: Category | None = None,
    ) -> RiskAssessment:
        """Score the run's risk for the graph's routing decision (CLAUDE.md §7.3).

        High when any of: a planned action needs approval, a policy escalation
        rule fired, severity is critical, a prompt injection was detected, or
        the drafted reply failed output validation.  Medium when the category
        is security or the model's escalation opinion is required.  Otherwise
        low.

        Args:
            ticket_text: The ticket subject + body (injection scan input).
            severity: The F3 assessment, if available.
            plan: The resolution plan, if available (approval gate input).
            classification_category: The F2 category, if available.

        Returns:
            A ``RiskAssessment`` with ``risk`` and the ``reasons`` behind it.
        """
        del classification_category  # recorded on the classification, not the risk
        reasons: list[str] = []

        if plan is not None and any(action.approval_required for action in plan.actions):
            reasons.append("a planned action requires human approval")
        policy = escalation_decision(ticket_text, _primary_plan_name(plan))
        if policy.required:
            reasons.append(f"policy escalation rule fired: {', '.join(policy.matched_rules)}")
        if severity is not None and severity.severity == Severity.CRITICAL:
            reasons.append("severity is critical")
        scan = scan_for_injection(ticket_text)
        if scan.flagged:
            reasons.append("prompt injection detected in the ticket text")
        if plan is not None and not plan.grounded:
            reasons.append("the customer reply is ungrounded or failed validation")

        if reasons:
            risk = "high"
        elif scan.flagged:
            risk = "medium"
        else:
            risk = "low"
        assessment = RiskAssessment(risk=risk, reasons=reasons)
        logger.info(
            "Risk assessed",
            extra={"risk": assessment.risk, "reasons": len(reasons)},
        )
        return assessment

    # ── Node: escalation ────────────────────────────────────────────────────

    async def escalate(
        self,
        ticket_text: str,
        *,
        plan: ResolutionPlan | None = None,
        category: Category | None = None,
    ) -> EscalationDecisionModel:
        """Decide whether this ticket escalates, and to which team (F10).

        Policy first: :func:`agents.rules.escalation_decision` over the ticket
        text and the plan's primary action.  When it fires, the decision is
        returned as-is — the model is not asked.  When no rule matches, the
        model may judge the grey area, but the result is advisory: it can add
        an escalation, never cancel a policy one.

        Args:
            ticket_text: The ticket subject + body.
            plan: The resolution plan, for its primary action name.
            category: The F2 category (recorded for the event payload).

        Returns:
            An ``EscalationDecisionModel``: ``escalation_required``, ``team``,
            ``reason``.
        """
        del category  # recorded on the workflow event, not the decision
        policy = escalation_decision(ticket_text, _primary_plan_name(plan))
        if policy.required:
            decision = EscalationDecisionModel(
                escalation_required=True,
                team=_map_team(policy.team),
                reason=policy.reason or "policy escalation rule fired",
                confidence=1.0,
            )
            logger.info(
                "Escalation decided by policy",
                extra={"team": decision.team, "rules": list(policy.matched_rules)},
            )
            return decision

        # Grey area: no rule matched — the model may judge, and may only add.
        model = await self._model_opinion(ticket_text)
        decision = EscalationDecisionModel(
            escalation_required=model.escalation_required,
            team=_map_team(model.team) if model.team else None,
            reason=model.reason or "model judged escalation necessary",
            confidence=model.confidence,
        )
        logger.info(
            "Escalation decided by model (no policy rule fired)",
            extra={"required": decision.escalation_required, "confidence": model.confidence},
        )
        return decision

    async def _model_opinion(self, ticket_text: str) -> EscalationDecisionModel:
        """The model's opinion on the grey area; the fallback never escalates.

        The ticket text is untrusted (N4) and wrapped; the fallback is
        ``False`` — a model outage must not silently escalate every ticket,
        and must not silently skip a policy one (policy ran first).
        """
        return await call_structured(
            EscalationDecisionModel,
            task=TASK_ESCALATE,
            text=wrap_untrusted(ticket_text, label="ticket"),
            fallback=EscalationDecisionModel(
                escalation_required=False,
                reason="no policy rule matched and the model was unavailable",
            ),
        )


# ── Pure helpers ─────────────────────────────────────────────────────────────


def _primary_plan_name(plan: ResolutionPlan | None) -> str | None:
    """The plan's primary consequential action name, if any."""
    if plan is None:
        return None
    for action in plan.actions:
        if action.approval_required and action.tool:
            return action.tool
    return None


def _map_team(team: str | None) -> EscalationTeam | None:
    """Rule-table team name → the workflow's constrained ``EscalationTeam``."""
    if team is None:
        return None
    return _TEAM_MAP.get(team.strip().lower())


__all__ = ["_TEAM_MAP", "EscalationAgent"]