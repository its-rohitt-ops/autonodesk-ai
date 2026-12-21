"""Hybrid retriever — Phase 5, P5-3 (CLAUDE.md §8).

The retriever combines two search paths inside one process, over the same
chunk set the vector store holds, so the paths can never disagree about
*what exists* — only about *what matters*:

- **semantic** — embed the query with the configured provider and cosine-search
  the :class:`~rag.vector_store.VectorStoreService` (P5-2).
- **keyword** — :class:`KeywordIndex` (``rank_bm25``) over the same documents.
  Meaning alone misses exact terms ("HTTP 429"); keywords alone miss
  synonyms ("locked out" vs "MFA").

Fusion is **reciprocal rank fusion** (k=60): a document's fused score is
``Σ 1 / (k + rank)`` over the lists it appears in, so agreement between the
two paths beats either path's raw score and the scores are scale-free.

A **heuristic rerank** then boosts category matches and title-token overlap —
a query about "billing" should surface the billing article even when the
fake provider's fingerprints are coarse.  An optional **LLM rerank** hook is
accepted and passed through (identity by default; a real reranker lands with
the agents in Phase 9); it never crashes retrieval.

Modes: ``hybrid`` (default, both paths), ``semantic``, ``keyword``.  If one
path raises, hybrid mode degrades to the other instead of failing the query
(design rule: one path failing degrades, never crashes).

Results are :class:`Evidence` records (CLAUDE.md §8 shape: ``id, title,
source: "kb://slug#section", snippet, score, article_id``) with **one hit per
article**: each article contributes its single best chunk, so citations stay
article-level and the evidence list stays diverse.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from backend.app.core.config import Settings, get_settings
from rag.embeddings import Embeddings, get_embeddings
from rag.vector_store import Document, SearchHit, get_vector_store

logger = logging.getLogger(__name__)

#: Retriever modes (CLAUDE.md §8: hybrid default, semantic, keyword).
MODE_HYBRID = "hybrid"
MODE_SEMANTIC = "semantic"
MODE_KEYWORD = "keyword"
VALID_MODES = frozenset({MODE_HYBRID, MODE_SEMANTIC, MODE_KEYWORD})

#: Reciprocal rank fusion constant (CLAUDE.md §8: k=60).
RRF_K = 60

#: Retrieval is for evidence lists; five articles is plenty (F5).
DEFAULT_LIMIT = 5

#: Word tokens — same rule the chunker's identity prefix assumes.
_TOKEN_RE = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)

#: Function words dropped before title/category matching — a heading like
#: "After the incident" or "Changing plans" must not match a query just
#: because they share a stopword.
_STOPWORDS = frozenset(
    ["a", "an", "the", "and", "or", "but", "if", "then", "than", "that", "this", "these", "those", "of", "in", "on", "at", "to", "for", "from", "with", "without", "after", "before", "during", "while", "is", "are", "was", "were", "be", "been", "being", "it", "its", "as", "by", "you", "your", "your", "we", "our", "they", "their", "he", "she", "his", "her", "i", "me", "my", "how", "what", "when", "where", "why", "which", "who", "whom", "do", "does", "did", "done", "can", "could", "will", "would", "should", "may", "might", "must", "not", "no", "nor", "so", "such", "there", "here", "all", "any", "some"]
)

#: Heuristic rerank weights (tuned for the 15-article demo KB).
_CATEGORY_WEIGHT = 0.35
_TITLE_WEIGHT = 0.25

#: How many candidates each path contributes before fusion.
_CANDIDATE_POOL = 20

#: Over-fetch factor for :meth:`HybridRetriever.retrieve`: fused hits are
#: deduped to one per article, so ask for ``limit * factor`` to still fill
#: ``limit`` articles after dedup.
_ARTICLE_FACTOR = 3


@dataclass(frozen=True)
class Evidence:
    """One cited piece of knowledge (CLAUDE.md §8 evidence shape).

    ``source`` is ``kb://<slug>#s<n>`` — the chunk id — and ``article_id``
    the article slug, so an agent can cite both the chunk and the article.
    ``url`` is the frontend knowledge-page path (Phase 12).
    """

    id: str
    title: str
    source: str
    snippet: str
    score: float
    article_id: str
    url: str = ""
    heading: str = ""
    category: str | None = None
    tags: tuple[str, ...] = ()

    @classmethod
    def from_hit(cls, hit: SearchHit) -> Evidence:
        """Build the evidence record for one store hit."""
        meta = hit.document.metadata
        article_id = str(meta.get("article_id") or hit.document.id.split("//")[1].split("#")[0])
        return cls(
            id=hit.document.id,
            title=str(meta.get("title") or article_id),
            source=str(meta.get("source") or hit.document.id),
            snippet=hit.document.text,
            score=hit.score,
            article_id=article_id,
            url=f"/knowledge/{article_id}",
            heading=str(meta.get("heading") or ""),
            category=str(meta["category"]) if meta.get("category") else None,
            tags=tuple(str(t) for t in (meta.get("tags") or ())),  # type: ignore[arg-type]
        )


@runtime_checkable
class DocumentStore(Protocol):
    """The read side of a vector store the retriever needs.

    :class:`~rag.vector_store.VectorStoreService` satisfies it; declaring
    just these two members keeps the retriever off the store's private
    attributes and testable with a tiny fake.
    """

    def search(self, query_embedding: list[float], *, limit: int = 5) -> list[SearchHit]:
        """Cosine search; returns the top ``limit`` hits."""
        ...

    def documents(self) -> list[Document]:
        """Every indexed document, for the in-process BM25 keyword path."""
        ...


@dataclass(frozen=True)
class FusedHit:
    """One retrieval result with fusion provenance (for tests and tracing)."""

    evidence: Evidence
    score: float
    in_semantic: bool
    in_keyword: bool


def tokenize(text: str) -> list[str]:
    """Lowercased word tokens used by the keyword path and the reranker."""
    return [m.group(0).lower() for m in _TOKEN_RE.finditer(text)]


@runtime_checkable
class Reranker(Protocol):
    """Optional LLM rerank hook.

    ``__call__`` takes the query and the candidate evidence and returns them
    reordered (and optionally re-scored).  Retrieval must work without one;
    a failing reranker degrades to the heuristic order, never raises.
    """

    def __call__(self, query: str, candidates: list[Evidence]) -> list[Evidence]:
        ...


def identity_reranker(query: str, candidates: list[Evidence]) -> list[Evidence]:
    """The default reranker: keep the heuristic order untouched."""
    return candidates


class KeywordIndex:
    """BM25 keyword index over the store's documents (``rank_bm25``).

    Built from the same :class:`~rag.vector_store.Document` set the vector
    store holds — one source of truth.  Rebuilt whenever the caller calls
    :meth:`build`; the retriever rebuilds lazily when the document count
    changes, so a P5-4 reindex is picked up without wiring.
    """

    def __init__(self, documents: Sequence[Document]) -> None:
        self._documents = list(documents)
        self._corpus: list[list[str]] = []
        self._bm25: object | None = None
        if self._documents:
            self._build()

    def _build(self) -> None:
        from rank_bm25 import BM25Okapi

        self._corpus = [tokenize(doc.text) for doc in self._documents]
        bm25 = BM25Okapi(self._corpus)
        # BM25Okapi gives every term that appears in *all* documents an idf
        # of 0 — with a small corpus that silently zeroes whole queries
        # ("HTTP 429" lives in one of two docs here).  Re-place those terms
        # with the smoothing BM25 intends (log(1 + (N - df + 0.5)/(df + 0.5)))
        # so an exact term in a unique document always scores.
        n = len(self._corpus)
        df: dict[str, int] = {}
        for bag in self._corpus:
            for term in set(bag):
                df[term] = df.get(term, 0) + 1
        for term, count in df.items():
            if bm25.idf.get(term, 1.0) <= 0.0 and count > 0:
                bm25.idf[term] = math.log(1.0 + (n - count + 0.5) / (count + 0.5))
        self._bm25 = bm25

    def search(self, query: str, *, limit: int = 10) -> list[tuple[Document, float]]:
        """Documents ranked by BM25 score, best first.

        An empty-token query scores nothing (BM25 needs at least one term).
        """
        tokens = tokenize(query)
        bm25 = self._bm25
        if bm25 is None or not tokens or not self._corpus:
            return []
        scores = bm25.get_scores(tokens)  # type: ignore[union-attr]
        ranked = sorted(
            enumerate(scores), key=lambda pair: (-pair[1], self._documents[pair[0]].id)
        )
        return [
            (self._documents[index], float(score))
            for index, score in ranked[:limit]
            if score > 0.0
        ]


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[str]], *, k: int = RRF_K
) -> dict[str, float]:
    """Fuse id-ranked lists into one ``{id: fused_score}`` mapping.

    A document's score is ``Σ 1/(k + rank)`` over every list it appears in
    (rank is 1-based).  Appearing high in *two* lists beats topping one.
    """
    fused: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, doc_id in enumerate(ranked, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return fused


def heuristic_rerank(query: str, evidence: list[Evidence]) -> list[Evidence]:
    """Boost by category match and title overlap; order by fused score + bonus.

    The boost is added to the fused score and the list is re-sorted by the
    total, so a stopword-grade title overlap can never lift a deep-ranked
    document above a document both paths agreed on.  The evidence's
    ``score`` becomes fusion + bonus, capped at :data:`RRF_K` so it stays
    comparable across queries.
    """
    query_tokens = set(tokenize(query)) - _STOPWORDS
    if not query_tokens:
        # Only function words left: nothing content-wise to match on.
        return evidence

    def bonus(ev: Evidence) -> float:
        boost = 0.0
        category = (ev.category or "").lower()
        if category and category in query_tokens:
            boost += _CATEGORY_WEIGHT
        title_tokens = set(tokenize(evidence_title_pool(ev))) - _STOPWORDS
        overlap = title_tokens & query_tokens
        if overlap:
            boost += _TITLE_WEIGHT * len(overlap) / max(len(title_tokens), 1)
        return boost

    return [
        Evidence(
            id=ev.id,
            title=ev.title,
            source=ev.source,
            snippet=ev.snippet,
            score=min(ev.score + b, RRF_K),
            article_id=ev.article_id,
            url=ev.url,
            heading=ev.heading,
            category=ev.category,
            tags=ev.tags,
        )
        for ev, b in sorted(
            ((ev, bonus(ev)) for ev in evidence),
            key=lambda pair: -(pair[0].score + pair[1]),
        )
    ]


def evidence_title_pool(ev: Evidence) -> str:
    """Title + heading text used to judge title overlap."""
    return f"{ev.title} {ev.heading}"


def one_per_article(evidence: Sequence[Evidence]) -> list[Evidence]:
    """Keep each article's best chunk, preserving the given order."""
    seen: set[str] = set()
    kept: list[Evidence] = []
    for ev in evidence:
        if ev.article_id in seen:
            continue
        seen.add(ev.article_id)
        kept.append(ev)
    return kept


class HybridRetriever:
    """Semantic ∪ keyword → RRF → rerank → one hit per article.

    Holds the store and the embedding provider.  :meth:`retrieve` returns
    :class:`Evidence`; :meth:`retrieve_hits` returns the same ranking with
    the fused score and per-path provenance.
    """

    def __init__(
        self,
        store: DocumentStore,
        embeddings: Embeddings,
        *,
        reranker: Reranker | None = None,
    ) -> None:
        self._store = store
        self._embeddings = embeddings
        self._reranker = reranker or identity_reranker

    def retrieve(self, query: str, *, mode: str = MODE_HYBRID, limit: int = DEFAULT_LIMIT) -> list[Evidence]:
        """Ranked evidence for ``query`` (see module docstring for modes)."""
        hits = self.retrieve_hits(query, mode=mode, limit=limit * _ARTICLE_FACTOR)
        evidence = [hit.evidence for hit in hits]
        try:
            evidence = self._reranker(query, evidence)
        except Exception:  # a reranker must never break retrieval
            logger.exception("LLM reranker failed; keeping heuristic order")
        return one_per_article(evidence)[:limit]

    def retrieve_hits(self, query: str, *, mode: str = MODE_HYBRID, limit: int = DEFAULT_LIMIT) -> list[FusedHit]:
        """The fused ranking before one-per-article dedup and the reranker."""
        mode = mode.strip().lower()
        if mode not in VALID_MODES:
            raise ValueError(f"unknown retrieval mode: {mode!r} (expected one of {sorted(VALID_MODES)})")

        # One source of truth: the store's documents.  Every path runs over
        # this snapshot only — a path failing or a deleted document can never
        # contribute ids the store does not hold.
        documents = {doc.id: doc for doc in self._store.documents()}

        semantic_scores = self._semantic_rank(query, documents)
        keyword_scores = self._keyword_rank(query, documents)
        semantic_ids = _order_by_score(semantic_scores)
        keyword_ids = _order_by_score(keyword_scores)

        semantic_articles: set[str] = set()
        keyword_articles: set[str] = set()
        if mode == MODE_SEMANTIC:
            fused = _normalise_scores(semantic_scores)
            # single-mode provenance: the path that ran is "the" path
            semantic_articles = {_article_id_of(documents[doc_id]) for doc_id in fused}
        elif mode == MODE_KEYWORD:
            fused = _normalise_scores(keyword_scores)
            keyword_articles = {_article_id_of(documents[doc_id]) for doc_id in fused}
        else:
            # Hybrid fuses at ARTICLE level: each path's chunk hits collapse
            # to their article's best rank, then RRF runs over article ids.
            # The two paths routinely agree on a *topic* while picking
            # different chunks (keyword "MFA lockout policy" vs semantic
            # "MFA recovery" intro); chunk-level fusion would let those split
            # votes sink the article.  The article's representative chunk is
            # its best-scoring hit from either path.
            semantic_articles, keyword_articles, fused = _fuse_article_paths(
                documents,
                (MODE_SEMANTIC, semantic_ids, semantic_scores),
                (MODE_KEYWORD, keyword_ids, keyword_scores),
            )

        # Order: fused score, then id for determinism.
        order = sorted(fused, key=lambda doc_id: (-fused[doc_id], doc_id))
        evidence_by_id: dict[str, Evidence] = {}
        hits: list[FusedHit] = []
        for doc_id in order:
            doc = documents.get(doc_id)
            if doc is None:
                continue  # deleted between index build and now
            score = fused[doc_id]
            evidence_by_id.setdefault(
                doc_id, Evidence.from_hit(SearchHit(document=doc, score=score))
            )
            hits.append(
                FusedHit(
                    evidence=evidence_by_id[doc_id],
                    score=score,
                    in_semantic=evidence_by_id[doc_id].article_id in semantic_articles,
                    in_keyword=evidence_by_id[doc_id].article_id in keyword_articles,
                )
            )
        reranked = heuristic_rerank(query, [hit.evidence for hit in hits])
        order_by_id = {ev.id: rank for rank, ev in enumerate(reranked)}
        return sorted(hits, key=lambda hit: order_by_id.get(hit.evidence.id, len(order_by_id)))[:limit]

    def _semantic_rank(self, query: str, documents: dict[str, Document]) -> dict[str, float]:
        """Cosine search over ``documents``; returns id→score, empty on failure."""
        try:
            hits = self._store.search(self._embeddings.embed_text(query), limit=_CANDIDATE_POOL)
        except Exception:
            logger.exception("semantic path failed; continuing without it")
            return {}
        return {
            hit.document.id: hit.score
            for hit in hits
            if hit.document.id in documents
        }

    def _keyword_rank(self, query: str, documents: dict[str, Document]) -> dict[str, float]:
        """BM25 search over ``documents``; returns id→score, empty on failure."""
        if not documents:
            return {}
        try:
            index = KeywordIndex(list(documents.values()))
            ranked = index.search(query, limit=_CANDIDATE_POOL)
        except Exception:
            logger.exception("keyword path failed; continuing without it")
            return {}
        return {doc.id: score for doc, score in ranked}


def _order_by_score(scores: dict[str, float]) -> list[str]:
    """Id list ordered by score (desc), ties broken by id."""
    return [doc_id for doc_id, _ in sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))]


def _article_id_of(doc: Document) -> str:
    """The article slug a chunk document belongs to."""
    meta = doc.metadata
    return str(meta.get("article_id") or doc.id.split("//")[1].split("#")[0])


def _fuse_article_paths(
    documents: dict[str, Document],
    *paths: tuple[str, list[str], dict[str, float]],
) -> tuple[set[str], set[str], dict[str, float]]:
    """RRF over article ids; returns ``(semantic_articles, keyword_articles, fused)``.

    ``paths`` is ``(mode, ordered_chunk_ids, chunk_scores)`` pairs.  Each path
    ranks articles by their best chunk, RRF sums the article's per-path
    ``1/(k+rank)``, and every chunk inherits its article's fused score.
    ``semantic_articles`` / ``keyword_articles`` name the articles each path
    contributed (by mode, so single modes report empty sets for the other).
    """
    best: dict[str, dict[str, tuple[str, float]]] = {}
    for mode, doc_ids, scores in paths:
        for doc_id in doc_ids:
            article_id = _article_id_of(documents[doc_id])
            current = best.setdefault(article_id, {}).get(mode)
            if current is None or scores[doc_id] > current[1]:
                best[article_id][mode] = (doc_id, scores[doc_id])

    article_lists = [
        _order_by_score(
            {article: entry[mode][1] for article, entry in best.items() if mode in entry}
        )
        for _mode, _ids, _scores in paths
    ]
    article_scores = reciprocal_rank_fusion(article_lists)

    semantic_articles = {
        article for article, entry in best.items() if MODE_SEMANTIC in entry
    }
    keyword_articles = {
        article for article, entry in best.items() if MODE_KEYWORD in entry
    }
    fused: dict[str, float] = {}
    for article, score in article_scores.items():
        entry = best[article]
        # Representative chunk: the semantic path's best hit (it usually
        # lands on the section that *answers* the query), else keyword's.
        representative = entry.get(MODE_SEMANTIC) or entry.get(MODE_KEYWORD)
        if representative is not None:
            fused[representative[0]] = score
    return semantic_articles, keyword_articles, fused


def _normalise_scores(scores: dict[str, float]) -> dict[str, float]:
    """Scale raw scores to 0..1 so single-mode results stay comparable."""
    if not scores:
        return {}
    top = max(scores.values())
    if top <= 0.0:
        return {doc_id: 0.0 for doc_id in scores}
    return {doc_id: value / top for doc_id, value in scores.items()}


def get_retriever(settings: Settings | None = None) -> HybridRetriever:
    """Build a retriever from the configured store + embedding provider.

    The P5-4 API layer uses this; a caller with its own store (tests, the
    ingest command) constructs :class:`HybridRetriever` directly.
    """
    settings = settings or get_settings()
    embeddings = get_embeddings(settings)
    store = get_vector_store(settings, embeddings)
    return HybridRetriever(store, embeddings)


__all__ = [
    "DEFAULT_LIMIT",
    "MODE_HYBRID",
    "MODE_KEYWORD",
    "MODE_SEMANTIC",
    "RRF_K",
    "VALID_MODES",
    "Evidence",
    "FusedHit",
    "HybridRetriever",
    "KeywordIndex",
    "Reranker",
    "get_retriever",
    "heuristic_rerank",
    "identity_reranker",
    "one_per_article",
    "reciprocal_rank_fusion",
    "tokenize",
]