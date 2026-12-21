"""Resolution Agent — P9-6 (CLAUDE.md §7.1, §7.4, F8/F9; PLAN_PHASE Phase 8).

One node: ``resolution_planning``.  It turns the diagnosis into a
:class:`ResolutionPlan` — summary, customer reply, internal notes and a list
of :class:`PlannedAction` — and is the only specialist that may *plan* a
consequential action (refund, demo reset, ticket update).

Three rules keep the plan honest:

* **approval is policy, not opinion** — every ``PlannedAction.approval_required``
  is copied from :meth:`ToolPolicy.describe`, never decided by the model
  (CLAUDE.md §7.4); a confident reply cannot argue the gate away;
* **the reply must be grounded** — with no retrieved evidence the draft is
  marked ``grounded=False`` and withheld from the customer rather than sent
  with invented citations (N5);
* **the reply is validated** — ``validate_customer_output`` runs before the
  plan leaves this node; a violation blanks the customer reply and flags the
  plan for the risk gate (N5, PLAN_PHASE Phase 7).

The model proposes wording only.  ``plan_actions`` is deterministic, so the
set of actions the graph may execute does not depend on a model's mood.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import Field

from agents.prompts import wrap_untrusted
from backend.app.core.guardrails import validate_customer_output
from backend.app.core.llm import call_structured
from backend.app.schemas.common import Category
from backend.app.schemas.workflow import (
    ActionKind,
    CustomerContext,
    Diagnosis,
    KnowledgeFindings,
    PlannedAction,
    ResolutionPlan,
    SeverityAssessment,
    _Model,
)
from backend.app.tools.policy import ToolPolicy, default_policy

logger = logging.getLogger(__name__)

#: Tools the plan may propose, in the order the graph prefers to show them.
_PLANNABLE_TOOLS: tuple[str, ...] = (
    "update_ticket",
    "create_refund_request",
    "reset_demo_setting",
)

#: Which category triggers which consequential action — deterministic.
_CATEGORY_ACTION: dict[str, str] = {
    "billing": "create_refund_request",
    "storage_quota": "reset_demo_setting",
}


class ResolutionAgent:
    """Draft the resolution plan a human approves (F8/F9).

    Stateless.  The policy is injectable so tests can pin refund behaviour
    without touching settings; production uses :func:`default_policy`.
    """

    def __init__(self, policy: ToolPolicy | None = None) -> None:
        """Optional policy override (tests); the default policy in production."""
        self._policy = policy if policy is not None else default_policy()

    # ── Node ────────────────────────────────────────────────────────────────

    async def run(
        self,
        *,
        subject: str,
        body: str,
        category: Category,
        diagnosis: Diagnosis | None = None,
        findings: KnowledgeFindings | None = None,
        context: CustomerContext | None = None,
        severity: SeverityAssessment | None = None,
    ) -> ResolutionPlan:
        """Build the resolution plan for one ticket.

        Args:
            subject: Ticket subject.
            body: Ticket body — untrusted (N4), wrapped before use.
            category: The F2 category; selects the deterministic action.
            diagnosis: The F7 diagnosis, if the node before it produced one.
            findings: The F5/F6 knowledge findings; empty evidence means the
                reply cannot be grounded.
            context: The customer context (for the internal notes).
            severity: The F3 severity, recorded in the internal notes.

        Returns:
            A ``ResolutionPlan`` with ``grounded`` set from the evidence and
            a customer reply that passed output validation.
        """
        grounded = bool(findings is not None and findings.evidence)
        actions = self.plan_actions(category, findings=findings, context=context)
        draft = await self._draft_reply(
            subject,
            body,
            category=category,
            diagnosis=diagnosis,
            findings=findings,
            grounded=grounded,
        )
        reply, ok = self._validate(draft, grounded=grounded)
        summary = self._summary(subject, category, severity, actions)
        notes = self._internal_notes(context, severity, diagnosis, findings)

        logger.info(
            "Resolution plan ready",
            extra={
                "grounded": grounded,
                "actions": len(actions),
                "approval_required": any(a.approval_required for a in actions),
                "reply_ok": ok,
            },
        )
        return ResolutionPlan(
            summary=summary,
            customer_reply=reply,
            internal_notes=notes,
            actions=actions,
            grounded=grounded and ok,
        )

    # ── F9: deterministic action planning ──────────────────────────────────

    def plan_actions(
        self,
        category: Category,
        *,
        findings: KnowledgeFindings | None = None,
        context: CustomerContext | None = None,
    ) -> list[PlannedAction]:
        """The actions the plan asks for, with policy-sourced approval flags.

        Deterministic (CLAUDE.md §7.1): the category picks at most one
        consequential tool, and ``update_ticket`` always rides along so the
        run writes its outcome.  ``approval_required`` comes from
        :class:`ToolPolicy` — the model never sets it.

        Args:
            category: The F2 category.
            findings: Not used today; kept so a future rule can gate on the
                evidence without changing the signature.
            context: Used only to note an enterprise customer in the detail.

        Returns:
            Ordered ``PlannedAction`` list, approvals copied from the policy.
        """
        del findings, context  # reserved; see docstring
        actions: list[PlannedAction] = []
        consequential = _CATEGORY_ACTION.get(str(category))
        if consequential is not None:
            actions.append(self._action(consequential, detail=_action_detail(consequential)))
        actions.append(
            PlannedAction(
                kind="update_ticket",
                detail="Record the investigation outcome on the ticket.",
                tool="update_ticket",
                args={"note": "workflow resolution plan"},
                approval_required=self._approval("update_ticket", {}),
            )
        )
        return actions

    def _action(self, tool: str, *, detail: str, args: dict[str, Any] | None = None) -> PlannedAction:
        """One ``PlannedAction`` with the approval flag from the policy."""
        payload = args or {}
        return PlannedAction(
            kind=_kind_for(tool),
            detail=detail,
            tool=tool,
            args=payload,
            approval_required=self._approval(tool, payload),
        )

    def _approval(self, tool: str, args: dict[str, Any]) -> bool:
        """``ToolPolicy`` verdict for one tool — the only source of the flag."""
        entry = self._policy.describe(tool, args)
        return entry.requires_approval

    # ── Reply drafting ──────────────────────────────────────────────────────

    async def _draft_reply(
        self,
        subject: str,
        body: str,
        *,
        category: Category,
        diagnosis: Diagnosis | None,
        findings: KnowledgeFindings | None,
        grounded: bool,
    ) -> str:
        """Draft the customer reply; empty when there is no evidence (N5).

        Without grounded evidence the honest reply is an empty string plus
        ``grounded=False`` — a made-up citation is worse than no reply, and
        the human still sees the internal notes and the plan.
        """
        if not grounded:
            return ""
        prompt = (
            f"Category: {category}\nSubject: {subject}\n"
            f"Description:\n{wrap_untrusted(body, label='ticket_body')}"
        )
        if diagnosis is not None and diagnosis.steps:
            prompt += "\nSuggested steps:\n" + "\n".join(f"- {s}" for s in diagnosis.steps[:5])
        if findings is not None and findings.evidence:
            prompt += "\nCite these articles:\n" + "\n".join(
                f"- {e.title} ({e.chunk_id})" for e in findings.evidence[:3]
            )
        draft = await call_structured(
            _ReplyDraft,
            task="reply",
            text=prompt,
            fallback=_ReplyDraft(reply=""),
        )
        return draft.reply

    def _validate(self, draft: str, *, grounded: bool) -> tuple[str, bool]:
        """N5 gate: validated text, or ``("", False)`` on a violation.

        A failed validation blanks the reply — the plan then carries
        ``grounded=False`` and the risk gate routes it to a human instead of
        shipping unvalidated text (PLAN_PHASE Phase 7).
        """
        if not grounded or not draft.strip():
            return "", False
        result = validate_customer_output(draft)
        if not result.ok:
            logger.warning(
                "Customer reply failed validation",
                extra={"violations": list(result.violations)},
            )
            return "", False
        return draft, True

    # ── Text helpers (deterministic, no model) ──────────────────────────────

    def _summary(
        self,
        subject: str,
        category: Category,
        severity: SeverityAssessment | None,
        actions: list[PlannedAction],
    ) -> str:
        """One line: what was planned and what it needs."""
        gate = "requires approval" if any(a.approval_required for a in actions) else "no approval needed"
        sev = f" (severity {severity.severity})" if severity is not None else ""
        return f"{category} issue — {subject.strip() or 'ticket'}{sev}; {gate}."

    def _internal_notes(
        self,
        context: CustomerContext | None,
        severity: SeverityAssessment | None,
        diagnosis: Diagnosis | None,
        findings: KnowledgeFindings | None,
    ) -> str:
        """Agent-facing notes: context, diagnosis and citations.  Never sent."""
        lines: list[str] = []
        if context is not None and context.found:
            lines.append(f"Customer: {context.customer.name} ({context.customer.plan}).")
            if context.subscription is not None:
                lines.append(f"Subscription: {context.subscription.status}.")
        if severity is not None:
            lines.append(f"Severity {severity.severity}: {severity.reason}")
        if diagnosis is not None and diagnosis.probable_causes:
            lines.append("Probable causes: " + "; ".join(diagnosis.probable_causes[:3]))
        if findings is not None and findings.evidence:
            lines.append(
                "Sources: " + ", ".join(e.chunk_id for e in findings.evidence[:3])
            )
        return "\n".join(lines)[:2000]


# ── Small model + pure helpers ───────────────────────────────────────────────


class _ReplyDraft(_Model):
    """The model's answer for this node: one draft reply, nothing else.

    A narrow schema on purpose — the model proposes wording, never the plan,
    the actions or the approval flags (those are deterministic).
    """

    reply: str = Field(default="", max_length=4000)


def _kind_for(tool: str) -> ActionKind:
    """Map a tool name to its ``ActionKind``; unknown tools are an escalate."""
    mapping: dict[str, ActionKind] = {
        "update_ticket": "update_ticket",
        "create_refund_request": "create_refund_request",
        "reset_demo_setting": "reset_demo_setting",
        "send_reply": "send_reply",
        "create_escalation": "escalate",
    }
    return mapping.get(tool, "escalate")


def _action_detail(tool: str) -> str:
    """A short human-readable detail for a consequential action."""
    return {
        "create_refund_request": "Refund/credit — consequential, needs human approval.",
        "reset_demo_setting": "Reset the demo workspace setting — consequential, needs approval.",
    }.get(tool, f"Run {tool} — needs approval.")


__all__ = ["ResolutionAgent"]