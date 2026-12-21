"""Troubleshooting Agent — P9-5 (CLAUDE.md §7.1, F7; PLAN_PHASE Phase 8).

One node: ``troubleshooting``.  Given the ticket text, the customer context
and the retrieved evidence, it produces a :class:`Diagnosis`: probable causes
and a numbered list of steps the agent (or the customer) should take.

**Model + rules, one LLM call.**  The provider proposes the diagnosis;
deterministic rules never over-rule it but *add* a category playbook step so
a model miss cannot leave the run empty (PLAN_PHASE Phase 8).  When the model
fails, :func:`~backend.app.core.llm.call_structured` returns the
deterministic fallback — the same playbook-only diagnosis — so the node never
raises on a provider outage (F14).

Steps are a plain list; numbering is the consumer's job (the UI renders
``1., 2., …`` from list order).  The model never formats "1." itself.
"""

from __future__ import annotations

import logging

from agents.prompts import wrap_untrusted
from backend.app.core.llm import call_structured
from backend.app.schemas.common import Category
from backend.app.schemas.workflow import (
    CustomerContext,
    Diagnosis,
    KnowledgeFindings,
)

logger = logging.getLogger(__name__)

#: Per-category deterministic steps appended after the model's list (F7).
#: Keyed by the F2 category; ``other`` is the catch-all.
CATEGORY_PLAYBOOKS: dict[str, tuple[str, ...]] = {
    "login_issue": (
        ("Verify the identity provider metadata (entity ID, SSO URL, certificate) "
         "still matches the CloudDesk app configuration."),
        "Check the service status page for an active SSO/authentication incident.",
    ),
    "billing": (
        ("Confirm the invoice line items and seat count against the subscription "
         "record before offering any credit."),
        "Any refund or credit is a consequential action and requires human approval.",
    ),
    "api_failure": (
        ("Check the caller's HTTP status code and response headers for the rate-limit "
         "window (429 responses carry Retry-After)."),
        "Review the API usage dashboard for the key's request volume over the window.",
    ),
    "storage_quota": (
        "Compare the workspace's used storage against its plan quota.",
        "List the largest files/folders to identify what to offload or delete.",
    ),
    "workspace_permissions": (
        "Confirm the user's role on the workspace and the folder's sharing settings.",
        "Check for a workspace-level restriction on external sharing.",
    ),
    "integration": (
        "Re-authorise the integration and confirm the webhook secret matches.",
        "Check the integration's connection log for the last error.",
    ),
    "account": (
        "Confirm the request is from the account owner or an authorised admin.",
        "Verify identity before any data-deletion or account-closure action.",
    ),
    "security": (
        "Preserve evidence: do not delete logs or rotate credentials without a record.",
        "Security incidents escalate to the security team; do not self-resolve.",
    ),
    "feature_request": (
        ("Log the request against the product roadmap and confirm no existing feature "
         "covers it."),
    ),
    "other": (
        "Reproduce the issue in a clean workspace to rule out customer-specific state.",
    ),
}


class TroubleshootingAgent:
    """Diagnose one ticket (F7): probable causes + numbered steps.

    Stateless.  The provider comes from ``call_structured`` (fake in DEMO
    mode, F14); tests can assert the deterministic fallback path by making
    the provider fail.
    """

    # ── Node ────────────────────────────────────────────────────────────────

    async def run(
        self,
        subject: str,
        body: str,
        *,
        category: Category,
        context: CustomerContext | None = None,
        findings: KnowledgeFindings | None = None,
    ) -> Diagnosis:
        """Build the diagnosis for one ticket.

        Args:
            subject: The ticket subject.
            body: The ticket body — untrusted text (N4), wrapped before use.
            category: The F2 category — selects the playbook steps.
            context: The customer context (for incident-aware causes).
            findings: The retrieved evidence (to cite in causes).

        Returns:
            A ``Diagnosis`` model: ``probable_causes`` and ``steps`` (ordered).
        """
        model = await self._diagnose(
            subject, body, category=category, context=context, findings=findings
        )
        steps = _with_playbook(model.steps, category)
        logger.info(
            "Troubleshooting diagnosis ready",
            extra={
                "causes": len(model.probable_causes),
                "steps": len(steps),
                "category": str(category),
            },
        )
        return Diagnosis(
            probable_causes=model.probable_causes or _fallback_causes(subject, category),
            steps=steps or list(CATEGORY_PLAYBOOKS.get(str(category), ())),
        )

    # ── Model call ──────────────────────────────────────────────────────────

    async def _diagnose(
        self,
        subject: str,
        body: str,
        *,
        category: Category,
        context: CustomerContext | None,
        findings: KnowledgeFindings | None,
    ) -> Diagnosis:
        """One guarded model call; the fallback is the playbook-only diagnosis.

        The ticket body is untrusted (N4): it is wrapped with a boundary and
        the security preamble, and the fallback is always available.
        """
        prompt = (
            f"Category: {category}\n"
            f"Subject: {subject}\n"
            f"Description:\n{wrap_untrusted(body, label='ticket_body')}"
        )
        if context is not None and context.incidents:
            prompt += f"\nActive incidents: {', '.join(context.incidents)}"
        if findings is not None and findings.evidence:
            titles = "; ".join(e.title or e.chunk_id for e in findings.evidence[:3])
            prompt += f"\nKnowledge base hits: {titles}"
        return await call_structured(
            Diagnosis,
            task="diagnose",
            text=prompt,
            fallback=_fallback_diagnosis(subject, category),
        )


# ── Deterministic helpers ────────────────────────────────────────────────────


def _with_playbook(steps: list[str], category: Category) -> list[str]:
    """Append the category playbook steps the model did not already give.

    De-duplicated on the normalised text so a model that happened to include
    a playbook step is not shown it twice.  Order: model first, playbook after.
    """
    out = [step for step in steps if step and step.strip()]
    seen = {_normalise(step) for step in out}
    for step in CATEGORY_PLAYBOOKS.get(str(category), ()):
        if _normalise(step) not in seen:
            out.append(step)
            seen.add(_normalise(step))
    return out


def _fallback_diagnosis(subject: str, category: Category) -> Diagnosis:
    """The no-model diagnosis: playbook steps and generic causes (F14)."""
    return Diagnosis(
        probable_causes=_fallback_causes(subject, category),
        steps=list(CATEGORY_PLAYBOOKS.get(str(category), ())),
    )


def _fallback_causes(subject: str, category: Category) -> list[str]:
    """Two generic causes when the model is unavailable."""
    label = subject.strip() or "the reported issue"
    return [
        f"The reported issue ({label}) matches the {category} category.",
        "The root cause is not yet confirmed; the steps below narrow it down.",
    ]


def _normalise(step: str) -> str:
    """Lower-cased, punctuation-stripped form for de-duplication."""
    return "".join(ch for ch in step.lower() if ch.isalnum())


__all__ = ["CATEGORY_PLAYBOOKS", "TroubleshootingAgent"]