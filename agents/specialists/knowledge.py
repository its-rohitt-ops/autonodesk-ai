"""Knowledge Agent — P9-4 (CLAUDE.md §7.1, F5/F6; PLAN_PHASE Phase 8).

Two jobs, one node: ``knowledge_retrieval``.

* **F5 — cited evidence**: hybrid retrieval over the knowledge base through
  the ``search_docs`` tool, returned as typed :class:`Evidence` items.  Every
  item carries its chunk id, so a reply that quotes it is checkable (N5).
* **F6 — similar resolved cases**: the deterministic Jaccard overlap between
  this ticket's token set and the resolved cases in
  ``sample_data/previous_resolutions.json``.  Deliberately not model-scored:
  a similarity a human can recompute by hand is auditable; a model's number
  is not (CLAUDE.md §7.1).

No LLM call: retrieval and overlap are both deterministic code paths.  The
tool registry is the only data access; a retrieval failure degrades to empty
evidence rather than crashing the run.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from backend.app.core.config import get_settings
from backend.app.schemas.common import Category
from backend.app.schemas.workflow import (
    Evidence,
    KnowledgeFindings,
    PreviousCase,
)
from backend.app.tools.registry import ToolRegistry, get_tool_registry

logger = logging.getLogger(__name__)

#: Number of KB chunks kept as evidence (the tool's own default).
TOP_K = 5
#: How many similar cases ride along with the evidence.
MAX_SIMILAR_CASES = 3
#: Jaccard floor — below this a "similar" case is noise, not evidence.
MIN_SIMILARITY = 0.1

_STOPWORDS = frozenset(
    {
        "the", "and", "for", "are", "but", "not", "you", "our", "with", "has",
        "have", "was", "were", "can", "this", "that", "from", "please", "all",
        "why", "how", "what", "when", "get", "one", "out", "its", "it's",
    }
)


class KnowledgeAgent:
    """Cited evidence and similar resolved cases (F5/F6).

    Stateless.  Tests may inject a tool registry with a stub ``search_docs``
    and a case file; production uses the shared registry and
    ``sample_data/previous_resolutions.json``.
    """

    def __init__(
        self,
        registry: ToolRegistry | None = None,
        *,
        cases_path: str | Path | None = None,
    ) -> None:
        """Optional registry and case file (tests); defaults in production."""
        self._registry = registry
        self._cases_path = Path(cases_path) if cases_path is not None else None

    @property
    def _tools(self) -> ToolRegistry:
        return self._registry if self._registry is not None else get_tool_registry()

    # ── Node ────────────────────────────────────────────────────────────────

    async def run(
        self,
        query: str,
        *,
        subject: str = "",
        category: Category | None = None,
        top_k: int = TOP_K,
    ) -> KnowledgeFindings:
        """Retrieve cited evidence and similar cases for one ticket.

        Args:
            query: Retrieval query — the ticket subject plus body, or the
                supervisor's keywords.
            subject: The ticket subject, used for the similar-case overlap.
            category: The F2 category; narrows nothing today but is recorded
                for the workflow event payload.
            top_k: How many chunks to keep.

        Returns:
            A ``KnowledgeFindings`` model: evidence, similar cases, mode.
        """
        evidence, mode, cache_hit = await self._evidence(query, top_k=top_k)
        cases = self._similar_cases(subject or query, category=category)
        logger.info(
            "Knowledge retrieval done",
            extra={
                "evidence": len(evidence),
                "similar_cases": len(cases),
                "mode": mode,
                "cache_hit": cache_hit,
            },
        )
        return KnowledgeFindings(
            evidence=evidence,
            similar_cases=cases,
            mode=mode,
            cache_hit=cache_hit,
        )

    # ── F5: cited evidence ──────────────────────────────────────────────────

    async def _evidence(
        self, query: str, *, top_k: int
    ) -> tuple[list[Evidence], str, bool]:
        """``search_docs`` tool → typed ``Evidence`` items.

        Returns ``(evidence, mode, cache_hit)``.  A tool failure (or a blank
        query) yields an empty list: no evidence is a degraded run, not a
        crash — the resolution step then marks the reply ungrounded instead of
        inventing citations.
        """
        text = (query or "").strip()
        if not text:
            return [], "hybrid", False
        result = await self._tools.execute(
            "search_docs", {"query": text, "top_k": top_k}
        )
        if not result.ok or not isinstance(result.data, list):
            logger.warning(
                "Knowledge retrieval failed",
                extra={"error": result.error},
            )
            return [], "hybrid", False
        evidence = [_to_evidence(row) for row in result.data if isinstance(row, dict)]
        evidence = [item for item in evidence if item is not None]
        # The cache flag is not part of the tool result; a hit shows up as a
        # zero-took_ms retrieval downstream, so we report False here honestly.
        return evidence, "hybrid", False

    # ── F6: similar resolved cases ──────────────────────────────────────────

    def _similar_cases(
        self, text: str, *, category: Category | None
    ) -> list[PreviousCase]:
        """Jaccard overlap of the ticket tokens against resolved cases (F6).

        Deterministic: the same two texts always give the same number, and a
        reviewer can recompute it.  Cases below :data:`MIN_SIMILARITY` are
        dropped; the top ``MAX_SIMILAR_CASES`` ride along.
        """
        cases = self._load_cases()
        if not cases or not (text or "").strip():
            return []
        ticket_tokens = _tokens(text)
        if not ticket_tokens:
            return []
        scored: list[tuple[float, dict[str, Any]]] = []
        for case in cases:
            case_tokens = _tokens(
                f"{case.get('subject', '')} {case.get('resolution_summary', '')}"
            )
            if not case_tokens:
                continue
            similarity = _jaccard(ticket_tokens, case_tokens)
            if similarity >= MIN_SIMILARITY:
                scored.append((similarity, case))
        scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("reference", ""))))
        out: list[PreviousCase] = []
        for similarity, case in scored[:MAX_SIMILAR_CASES]:
            out.append(
                PreviousCase(
                    reference=str(case.get("reference", "")),
                    subject=str(case.get("subject", "")),
                    category=_enum(Category, case.get("category")),
                    resolution_summary=str(case.get("resolution_summary", ""))[:500],
                    root_cause=str(case.get("root_cause", ""))[:200],
                    similarity=round(similarity, 4),
                )
            )
        del category  # recorded on the findings, not on the case match
        return out

    def _load_cases(self) -> list[dict[str, Any]]:
        """The resolved-case corpus as dicts; ``[]`` when unavailable.

        Read fresh each call: the file is small demo data, and re-reading
        keeps tests that write their own case file correct without cache
        invalidation.
        """
        path = self._cases_path or (
            Path(get_settings().SAMPLE_DATA_DIR) / "previous_resolutions.json"
        )
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("previous_resolutions.json unavailable", extra={"error": str(exc)})
            return []
        if isinstance(raw, list):
            return [row for row in raw if isinstance(row, dict)]
        if isinstance(raw, dict):
            for key in ("items", "resolutions", "cases"):
                value = raw.get(key)
                if isinstance(value, list):
                    return [row for row in value if isinstance(row, dict)]
        return []


# ── Pure helpers ─────────────────────────────────────────────────────────────


def _to_evidence(row: dict[str, Any]) -> Evidence | None:
    """One ``_evidence_dict`` row → the workflow ``Evidence`` model.

    The chunk ``id`` is the citation (required); a row without one is dropped
    rather than carried as an uncited claim.
    """
    chunk_id = str(row.get("id") or "").strip()
    if not chunk_id:
        return None
    return Evidence(
        chunk_id=chunk_id,
        article_slug=str(row.get("source") or row.get("article_id") or ""),
        title=str(row.get("title") or ""),
        heading=str(row.get("heading") or ""),
        snippet=str(row.get("snippet") or ""),
        score=float(row.get("score") or 0.0),
        mode="hybrid",
    )


def _tokens(text: str) -> frozenset[str]:
    """Lower-cased content-word token set, stopwords dropped (F6)."""
    out: set[str] = set()
    for raw in (text or "").replace("/", " ").split():
        word = "".join(ch for ch in raw.lower() if ch.isalnum())
        if len(word) > 2 and word not in _STOPWORDS:
            out.add(word)
    return frozenset(out)


def _jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    """Jaccard similarity |A ∩ B| / |A ∪ B|; 0.0 when both are empty."""
    if not left or not right:
        return 0.0
    union = left | right
    return len(left & right) / len(union)


def _enum(enum_cls: type, value: Any) -> Any:
    """Coerce a case-file value into ``enum_cls`` or ``None``."""
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value.strip().lower())
        except ValueError:
            return None
    return None


__all__ = [
    "MAX_SIMILAR_CASES",
    "MIN_SIMILARITY",
    "TOP_K",
    "KnowledgeAgent",
]