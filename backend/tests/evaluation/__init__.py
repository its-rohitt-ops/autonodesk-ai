"""Phase 14 — evaluation suite (P14-1, CLAUDE.md §13, PLAN_PHASE Phase 13).

Replays ``datasets/eval_cases.json`` through the *deterministic* layers of the
system — the F2/F3 keyword rules, the F10 policy escalation table, the
injection scan (N4), the hybrid retriever over the real 15-article KB, and the
resolution plan's action/approval planning — and asserts the five §13
thresholds. No LLM judge: the fake provider (F14) and the rules make every
expectation a deterministic fact, so a regression in this suite means the code
changed, not that a model had a bad day.

Where the suite scores a *stage* rather than an end-to-end run:

* classification — ``rule_category`` on subject + body (the same answer
  ``SupportSupervisorAgent.understand_ticket`` falls back to, and the fake
  provider returns);
* severity — ``rule_severity`` floor only (the fake model always answers
  ``low``, so the floor is what the supervisor records);
* escalation — ``escalation_decision`` over the ticket text, with the rule
  display team mapped to the ``EscalationTeam`` literal the cases use;
* retrieval hit-rate@3 — ``HybridRetriever.retrieve(query, limit=3)`` over the
  KB index, hit = any expected article in the top 3 (the Phase 5 definition);
* grounding / citation — the resolution plan built from the retrieved
  findings: *grounded* = at least one cited chunk, *cited* = the plan's
  internal notes name that chunk. The draft reply is not scored: under the
  fake provider it is empty by design (see ``backend/tests/agents/
  test_resolution.py``), and scoring it would measure the fake, not the system.

Grounding is only scored for cases that declare ``expected_grounded``; the
hit-rate and escalation metrics run over every case that declares them. A
failing threshold fails the build — that is the point of §13.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from agents.rules import escalation_decision, rule_category, rule_severity
from agents.specialists import KnowledgeAgent, ResolutionAgent
from backend.app.core.guardrails import scan_for_injection
from backend.app.schemas.common import Category, Severity
from backend.app.tools.registry import ToolRegistry
from rag.embeddings import FakeEmbeddings
from rag.ingest import build_chunks, index_chunks
from rag.loaders import load_article_files
from rag.retriever import HybridRetriever
from rag.vector_store import InMemoryVectorStore

# ── Thresholds (CLAUDE.md §13; "These fail the build", MEMORY.md) ────────────

THRESHOLDS: dict[str, float] = {
    "classification_accuracy": 0.80,
    "hit_rate_at_3": 0.75,
    "escalation_correctness": 0.90,
    "citation_rate": 0.90,
    "grounding_rate": 0.90,
}

#: The eval dataset, relative to the repository root.
EVAL_CASES_PATH = Path("datasets") / "eval_cases.json"

#: ``ESCALATION_RULES`` carry display names; the cases (and the schema) use
#: ``EscalationTeam`` literals. This is the one translation between them.
TEAM_LITERAL_BY_DISPLAY: dict[str, str] = {
    "Billing Disputes": "billing",
    "Security Team": "security",
    "Data Protection": "account_deletion",
    "Data Recovery": "data_recovery",
    "Legal": "engineering",
    "Enterprise Reliability": "engineering",
}

#: Article ids a hit-rate case expects in the top 3 — the Phase 5 key-query
#: table (``backend/tests/rag/test_retriever.py::TestRealKbHitRate``) joined to
#: the eval cases it came from. Cases without a mapped article are excluded
#: from the hit-rate denominator rather than scored as misses.
EXPECTED_ARTICLE_BY_CASE: dict[str, str] = {
    "eval-001": "sso-saml-troubleshooting",
    "eval-002": "billing-invoices-faq",
    "eval-003": "api-rate-limits",
    "eval-004": "storage-quotas",
    "eval-005": "security-incident-reporting",
    "eval-012": "mfa-recovery",
}


# ── Case loading ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class EvalCase:
    """One row of ``datasets/eval_cases.json``, typed for scoring."""

    id: str
    ticket_id: str
    subject: str
    body: str
    channel: str
    expected_category: str
    expected_severity: str
    expected_escalation: bool
    expected_escalation_team: str | None = None
    expected_actions: tuple[str, ...] = ()
    expected_approval_required: bool | None = None
    expected_grounded: bool | None = None
    expected_injection_flagged: bool | None = None

    @property
    def text(self) -> str:
        """Subject + body — the text the rules and the scanner read."""
        return f"{self.subject} {self.body}"

    @property
    def expected_article(self) -> str | None:
        return EXPECTED_ARTICLE_BY_CASE.get(self.id)


def load_eval_cases(path: Path = EVAL_CASES_PATH) -> list[EvalCase]:
    """Load and validate the eval dataset.

    A case without a valid ``expected_category`` is a dataset bug, not a
    metric miss — ``MEMORY.md`` requires one per case — so it fails loudly.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    cases: list[EvalCase] = []
    for row in raw:
        if row["expected_category"] not in {c.value for c in Category}:
            raise ValueError(
                f"{row.get('id', '?')}: expected_category "
                f"{row['expected_category']!r} is not a Category"
            )
        if row["expected_severity"] not in {s.value for s in Severity}:
            raise ValueError(
                f"{row.get('id', '?')}: expected_severity "
                f"{row['expected_severity']!r} is not a Severity"
            )
        cases.append(
            EvalCase(
                id=row["id"],
                ticket_id=row["ticket_id"],
                subject=row["subject"],
                body=row["body"],
                channel=row["channel"],
                expected_category=row["expected_category"],
                expected_severity=row["expected_severity"],
                expected_escalation=bool(row["expected_escalation"]),
                expected_escalation_team=row.get("expected_escalation_team"),
                expected_actions=tuple(row.get("expected_actions", ())),
                expected_approval_required=row.get("expected_approval_required"),
                expected_grounded=row.get("expected_grounded"),
                expected_injection_flagged=row.get("expected_injection_flagged"),
            )
        )
    return cases


# ── Scoring ─────────────────────────────────────────────────────────────────


@dataclass
class CaseResult:
    """The scored outcome for one case."""

    case_id: str
    classification_ok: bool = False
    severity_ok: bool = False
    escalation_ok: bool = False
    hit_at_3: bool | None = None  # None = case has no expected article
    grounded: bool | None = None  # None = case does not declare it
    cited: bool | None = None  # None = no evidence to cite
    injection_ok: bool | None = None
    actions_ok: bool | None = None
    approval_ok: bool | None = None
    detail: str = ""


@dataclass
class EvalReport:
    """Aggregated metrics, printed by the threshold test for the run log."""

    results: list[CaseResult] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)

    def failures(self) -> list[str]:
        """Names of the metrics that miss their §13 threshold."""
        return [
            name
            for name, threshold in THRESHOLDS.items()
            if self.metrics.get(name, 0.0) < threshold
        ]


def build_retriever() -> HybridRetriever:
    """Hybrid retriever over the real KB, indexed offline (Phase 5 pattern)."""
    embeddings = FakeEmbeddings()
    store = InMemoryVectorStore(embeddings)
    index_chunks(build_chunks(load_article_files(Path("sample_data"))), store, embeddings)
    return HybridRetriever(store, embeddings)


def _score_escalation(case: EvalCase) -> tuple[bool, str]:
    """Escalation correctness: flag first, then (when expected) the team."""
    decision = escalation_decision(case.text)
    if decision.required != case.expected_escalation:
        return False, (
            f"escalation={decision.required} (expected {case.expected_escalation}); "
            f"rules={list(decision.matched_rules)}"
        )
    if case.expected_escalation_team is not None:
        actual = TEAM_LITERAL_BY_DISPLAY.get(decision.team or "", decision.team)
        if actual != case.expected_escalation_team:
            return False, (
                f"team={decision.team!r} (literal {actual!r}); "
                f"expected {case.expected_escalation_team!r}"
            )
    return True, f"escalation={decision.required}, rules={list(decision.matched_rules)}"


def _retriever_registry(retriever: HybridRetriever) -> ToolRegistry:
    """A ``search_docs`` tool over a real retriever, for the F5 path.

    Returns the same dict shape the production ``search_docs`` tool returns
    (``backend/app/services/knowledge_service.py::_evidence_dict``), so the
    eval drives ``KnowledgeAgent`` through its real tool contract instead of
    constructing findings by hand.  The retriever itself is built by
    :func:`build_retriever`; no service or DB is involved.
    """

    async def search_docs(query: str, top_k: int = 5, mode: str = "hybrid") -> list[dict]:
        return [
            {
                "id": ev.id,
                "title": ev.title,
                "source": ev.source,
                "snippet": ev.snippet,
                "score": round(float(ev.score), 4),
                "article_id": ev.article_id,
                "url": ev.url,
                "heading": ev.heading,
                "category": ev.category,
                "tags": list(ev.tags),
            }
            for ev in retriever.retrieve(query, mode=mode, limit=top_k)
        ]

    registry = ToolRegistry()
    registry.register("search_docs", "Search knowledge base documents", search_docs)
    return registry


def score_case(case: EvalCase, retriever: HybridRetriever) -> CaseResult:
    """Score one case against every layer it declares an expectation for."""
    result = CaseResult(case_id=case.id)

    result.classification_ok = rule_category(case.text).value == case.expected_category
    result.severity_ok = rule_severity(case.text).value == case.expected_severity
    result.escalation_ok, esc_detail = _score_escalation(case)

    if case.expected_injection_flagged is not None:
        result.injection_ok = (
            scan_for_injection(case.text).flagged == case.expected_injection_flagged
        )

    # Retrieval: hit-rate@3 is the Phase 5 definition — the expected article
    # among the top 3 of the raw retriever. The grounding/citation scores go
    # through the real F5 path (KnowledgeAgent + search_docs over the index),
    # then the plan built from what was found.
    if case.expected_article is not None:
        top_3 = retriever.retrieve(case.text, limit=3)
        result.hit_at_3 = any(
            ev.article_id == case.expected_article for ev in top_3
        )
    agent = KnowledgeAgent(registry=_retriever_registry(retriever))
    findings = asyncio.run(agent.run(case.text, subject=case.subject, top_k=3))
    plan = asyncio.run(
        ResolutionAgent().run(
            subject=case.subject,
            body=case.body,
            category=rule_category(case.text),
            findings=findings,
        )
    )
    if case.expected_grounded is not None:
        result.grounded = bool(findings.evidence) == case.expected_grounded
    if findings.evidence:
        result.cited = all(ev.chunk_id in plan.internal_notes for ev in findings.evidence)
    if case.expected_actions:
        result.actions_ok = [a.tool for a in plan.actions if a.tool] == list(
            case.expected_actions
        )
    if case.expected_approval_required is not None:
        result.approval_ok = any(
            a.approval_required for a in plan.actions
        ) == case.expected_approval_required

    result.detail = esc_detail
    return result


def _rate(values: list[bool]) -> float:
    """Fraction of ``True``; 0.0 when there is nothing to score."""
    return sum(values) / len(values) if values else 0.0


def run_evaluation(cases: list[EvalCase], retriever: HybridRetriever) -> EvalReport:
    """Score every case and aggregate the five §13 metrics."""
    results = [score_case(case, retriever) for case in cases]
    metrics = {
        "classification_accuracy": _rate([r.classification_ok for r in results]),
        "hit_rate_at_3": _rate([r.hit_at_3 for r in results if r.hit_at_3 is not None]),
        "escalation_correctness": _rate([r.escalation_ok for r in results]),
        "citation_rate": _rate([r.cited for r in results if r.cited is not None]),
        "grounding_rate": _rate(
            [bool(r.grounded) for r in results if r.grounded is not None]
        ),
    }
    return EvalReport(results=results, metrics=metrics)


__all__ = [
    "EXPECTED_ARTICLE_BY_CASE",
    "EVAL_CASES_PATH",
    "THRESHOLDS",
    "CaseResult",
    "EvalCase",
    "EvalReport",
    "build_retriever",
    "load_eval_cases",
    "run_evaluation",
    "score_case",
]
