"""Support Supervisor — P9-2 (CLAUDE.md §7.1, F2/F3/F11; PLAN_PHASE Phase 8).

Three nodes, one specialist:

* ``understand_ticket`` — classify into one of 10 categories (F2) with a
  one-line summary and confidence; the keyword rules are the deterministic
  fallback so the workflow always has something to carry forward.
* ``assess_severity`` — severity with reason (F3); the rule floor can only
  **raise** the model score, never lower it (CLAUDE.md §7.2).
* ``ticket_summary`` — the durable summary written to the ticket after every
  run (F11).

Every LLM call goes through ``call_structured`` with the rule-based answer as
the ``fallback``, so a provider failure never crashes the graph and the
workflow always has a deterministic answer to continue with.

No direct SQL, no provider SDK import, no tool calls — the Supervisor reads
the ticket text the graph already loaded (CLAUDE.md §4.2 — layering rule).
"""

from __future__ import annotations

import logging
from typing import Any

from agents.prompts import wrap_untrusted
from agents.rules import rule_category, rule_severity
from backend.app.core.guardrails import scan_for_injection
from backend.app.core.llm import (
    TASK_CLASSIFY,
    TASK_SEVERITY,
    call_structured,
)
from backend.app.schemas.common import Category, Severity
from backend.app.schemas.workflow import (
    Classification,
    SeverityAssessment,
    TicketSummaryModel,
)

logger = logging.getLogger(__name__)


class SupportSupervisorAgent:
    """Understand, classify, assess severity and summarise (F2/F3/F11).

    Stateless: every method is a pure function of its arguments. The graph
    (Phase 10) owns state; this agent only produces typed answers.
    """

    def __init__(self, provider: Any | None = None) -> None:
        """Accept an optional pre-built provider (tests inject a mock).

        When ``None``, ``call_structured`` uses ``get_llm()`` internally,
        which in the default ``LLM_PROVIDER=fake`` config returns the
        offline ``FakeLLM`` (F14).
        """
        self._provider = provider

    # ── Nodes ───────────────────────────────────────────────────────────────

    async def understand_ticket(self, ticket_text: str) -> Classification:
        """Classify ticket text into one of 10 categories (F2).

        The keyword rules in ``rule_category`` are the deterministic fallback:
        when they match, confidence is 0.9; when they return ``OTHER`` (a
        genuine grey area), confidence is 0.3 and the workflow can act on
        that. The untrusted ticket text is wrapped before it reaches the
        prompt (CLAUDE.md §14 rule 6, N4).

        Returns:
            A ``Classification`` model: category, summary, confidence, keywords.
        """
        wrapped = wrap_untrusted(ticket_text, label="ticket")
        fallback = Classification(
            category=rule_category(ticket_text),
            summary=_one_line(ticket_text),
            confidence=0.9 if rule_category(ticket_text) is not Category.OTHER else 0.3,
            keywords=_keywords(ticket_text),
        )
        result = await call_structured(
            Classification,
            task=TASK_CLASSIFY,
            text=wrapped,
            context={"raw_text": ticket_text},
            provider=self._provider,
            fallback=fallback,
        )
        logger.info(
            "Supervisor classified ticket",
            extra={
                "category": result.category,
                "confidence": result.confidence,
            },
        )
        return result

    async def assess_severity(self, ticket_text: str) -> SeverityAssessment:
        """Assess severity with the reason in the same object (F3).

        The rule floor in ``rule_severity`` can **raise** the model's score,
        never lower it (CLAUDE.md §7.2). The fake provider always answers
        ``low``, so the floor is what makes the answer correct — the honest
        simulation of a model that under-reads an angry ticket.

        Returns:
            A ``SeverityAssessment`` model: severity and reason.
        """
        wrapped = wrap_untrusted(ticket_text, label="ticket")
        floor = rule_severity(ticket_text)
        fallback = SeverityAssessment(
            severity=floor,
            reason="deterministic rule floor applied; no model score above the floor",
        )
        result = await call_structured(
            SeverityAssessment,
            task=TASK_SEVERITY,
            text=wrapped,
            context={"raw_text": ticket_text},
            provider=self._provider,
            fallback=fallback,
        )
        # §7.2: the rule floor can only RAISE the model answer, never lower it.
        # Apply the floor as a post-processing step so it works even when the
        # provider succeeds (the fake always returns LOW).
        _rank = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2, Severity.CRITICAL: 3}
        if _rank[floor] > _rank[result.severity]:
            result = SeverityAssessment(
                severity=floor,
                reason="deterministic rule floor raised the model's assessment",
            )
        logger.info(
            "Supervisor assessed severity",
            extra={"severity": result.severity, "reason": result.reason},
        )
        return result

    async def ticket_summary(
        self,
        classification: Classification,
        severity: SeverityAssessment,
    ) -> TicketSummaryModel:
        """Produce the durable summary written to the ticket (F11).

        This is deterministic — no model call — because the summary is a
        concatenation of the classification and severity results, not a
        fresh judgement. The tags are the keywords from the classification.

        Args:
            classification: The F2 classification from ``understand_ticket``.
            severity: The F3 severity from ``assess_severity``.

        Returns:
            A ``TicketSummaryModel``: summary string and tag list.
        """
        summary_text = (
            f"[{classification.category}] {classification.summary} "
            f"(severity: {severity.severity}; {severity.reason})"
        )
        tags = list(classification.keywords)
        if severity.severity in (Severity.HIGH, Severity.CRITICAL):
            tags.append(severity.severity)
        # Scan for injection signal so risk stays raised (advisory, N4).
        scan = scan_for_injection(classification.summary + " " + severity.reason)
        if scan.flagged:
            tags.extend(scan.patterns)
        return TicketSummaryModel(
            summary=summary_text[:1000],
            tags=tags,
        )


# ── Deterministic text helpers (no tokeniser dependency) ────────────────────


def _one_line(text: str, limit: int = 200) -> str:
    """First sentence of ``text`` as the one-line summary (F2)."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return "No ticket text supplied."
    for sep in (". ", "! ", "? "):
        head, found, _ = cleaned.partition(sep)
        if found and len(head) > 20:
            cleaned = head + "."
            break
    return cleaned[:limit].rstrip()


def _keywords(text: str, limit: int = 6) -> list[str]:
    """Up to ``limit`` most frequent content words — the retrieval query."""
    counts: dict[str, int] = {}
    for raw in (text or "").replace("/", " ").split():
        word = "".join(ch for ch in raw.lower() if ch.isalnum())
        if len(word) > 2:
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _ in ranked[:limit]]


__all__ = ["SupportSupervisorAgent"]