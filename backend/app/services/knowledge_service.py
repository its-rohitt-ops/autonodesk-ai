"""Knowledge service — Phase 5, P5-4 (CLAUDE.md §8, API contract §Knowledge base).

The API-facing half of the RAG pipeline.  Two operations, both thin on
purpose — the pipeline itself lives in :mod:`rag`:

- :func:`search_knowledge` — query the configured retriever
  (``rag.retriever.HybridRetriever``) and return ``Evidence`` dicts in the
  contract shape ``{ results, mode, took_ms }``.
- :func:`reindex_knowledge` — load ``sample_data/knowledge_base/*.md``,
  chunk, embed and upsert into the configured vector store; returns the
  indexed chunk count.  Admin-only at the route layer; the service trusts
  its caller.

Design notes:

- The in-memory vector store is **per-process** (P5-2).  A fresh server
  starts empty; the lifespan bootstrap indexes the KB once when the store
  reports empty, so ``POST /knowledge/search`` works out of the box and the
  admin reindex route stays the explicit "recreate the collection" tool
  (CLAUDE.md §8).  With ``VECTOR_STORE=qdrant`` the collection survives
  restarts and the bootstrap never touches it.
- The store and retriever are built once per process and cached; tests
  reset the module-level holder with :func:`reset_knowledge_service`.
- No repository, no ticket knowledge (CLAUDE.md §4.2): this service only
  talks to ``rag/`` and the file system.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from backend.app.core.config import Settings, get_settings
from memory.short_term import build_cache_key
from rag.embeddings import Embeddings
from rag.ingest import build_chunks, index_chunks
from rag.loaders import load_article_files
from rag.retriever import DEFAULT_LIMIT, VALID_MODES, HybridRetriever
from rag.vector_store import VectorStoreService

logger = logging.getLogger(__name__)

#: Retrieval limit guards — the contract's ``top_k`` is bounded server-side.
MAX_TOP_K = 20

_retriever: HybridRetriever | None = None
_store: VectorStoreService | None = None


class KnowledgeServiceError(Exception):
    """A knowledge operation failed; ``status_code`` maps to the contract."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def reset_knowledge_service() -> None:
    """Drop the cached store/retriever (tests, settings changes)."""
    global _retriever, _store
    _retriever = None
    _store = None


def get_knowledge_store(settings: Settings | None = None) -> VectorStoreService:
    """The configured vector store, built once per process."""
    global _store
    if _store is None:
        from rag.vector_store import get_vector_store

        settings = settings or get_settings()
        _store = get_vector_store(settings)
    return _store


def get_knowledge_retriever(settings: Settings | None = None) -> HybridRetriever:
    """The configured retriever over the cached store (one build per process)."""
    global _retriever
    if _retriever is None:
        from rag.embeddings import get_embeddings
        from rag.retriever import HybridRetriever

        settings = settings or get_settings()
        embeddings: Embeddings = get_embeddings(settings)
        _retriever = HybridRetriever(get_knowledge_store(settings), embeddings)
    return _retriever


def bootstrap_knowledge_base() -> int:
    """Index the KB when the store is empty; returns the indexed chunk count.

    Called from the app lifespan (P5-4).  A store that already holds chunks
    — a real Qdrant collection, or a restarted process that indexed already
    — is left untouched: bootstrap fills, it never recreates.  A broken
    knowledge base degrades the search to "no results", it does not stop
    the server from booting.
    """
    store = get_knowledge_store()
    if store.count() > 0:
        return 0
    try:
        indexed = reindex_knowledge()
    except Exception:
        logger.warning("knowledge bootstrap skipped: index failed", exc_info=True)
        return 0
    return indexed


def search_knowledge(
    query: str,
    *,
    top_k: int | None = None,
    mode: str = "hybrid",
    use_cache: bool = True,
) -> dict[str, Any]:
    """Contract ``POST /knowledge/search`` → ``{ results, mode, took_ms }``.

    ``query`` must be non-blank; ``top_k`` defaults to 5 and is capped at
    :data:`MAX_TOP_K`; ``mode`` must be one of the retriever's modes
    (hybrid/semantic/keyword).  Raises :class:`KnowledgeServiceError` with
    status 400 otherwise.

    ``use_cache`` reads and writes the short-term retrieval cache
    (P8-1, CLAUDE.md §7.5) under the key ``rag:{mode}:{category}:{top_k}:{query}``
    with a 300-second TTL.  The cache holds the same dicts this function
    returns, so a hit skips the retriever entirely.  A cache failure is never
    fatal: :mod:`memory.short_term` already degrades to a miss.
    """
    query = (query or "").strip()
    if not query:
        raise KnowledgeServiceError(400, "query must not be blank")
    limit = DEFAULT_LIMIT if top_k is None else int(top_k)
    if limit <= 0:
        raise KnowledgeServiceError(400, "top_k must be positive")
    limit = min(limit, MAX_TOP_K)

    mode = (mode or "hybrid").strip().lower()
    if mode not in VALID_MODES:
        raise KnowledgeServiceError(
            400, f"unknown mode {mode!r} (expected one of {sorted(VALID_MODES)})"
        )

    cache_key = build_cache_key(mode, None, limit, query) if use_cache else ""
    if use_cache:
        cached = _short_term().cache_get(cache_key)
        if cached is not None:
            logger.debug("knowledge search cache hit", extra={"key": cache_key})
            return {"results": cached, "mode": mode, "took_ms": 0.0}

    retriever = get_knowledge_retriever()
    started = time.perf_counter()
    evidence = retriever.retrieve(query, mode=mode, limit=limit)
    took_ms = round((time.perf_counter() - started) * 1000, 3)
    results = [_evidence_dict(item) for item in evidence]

    if use_cache:
        _short_term().cache_set(cache_key, results)

    return {
        "results": results,
        "mode": mode,
        "took_ms": took_ms,
    }


def _short_term() -> Any:
    """The short-term memory facade, imported lazily to keep ``rag``/service import
    order free of a Redis client at module load."""
    from memory.short_term import get_short_term_memory

    return get_short_term_memory()


def _evidence_dict(item: Any) -> dict[str, Any]:
    """One ``Evidence`` → the contract's JSON shape (CLAUDE.md §8)."""
    return {
        "id": item.id,
        "title": item.title,
        "source": item.source,
        "snippet": item.snippet,
        "score": round(float(item.score), 4),
        "article_id": item.article_id,
        "url": item.url,
        "heading": item.heading,
        "category": item.category,
        "tags": list(item.tags),
    }


def reindex_knowledge(data_dir: str | Path | None = None) -> int:
    """Contract ``POST /knowledge/reindex`` → the indexed chunk count.

    Loads the knowledge base (``Settings.SAMPLE_DATA_DIR`` by default),
    chunks every article, embeds every chunk and upserts into the store.
    Stable chunk ids make this replace the collection, never duplicate it.
    Raises :class:`KnowledgeServiceError` with status 502 on a missing or
    broken knowledge base or a bad store/embedding configuration.
    """
    from rag.embeddings import get_embeddings

    settings = get_settings()
    base = Path(data_dir) if data_dir is not None else Path(settings.SAMPLE_DATA_DIR)
    try:
        articles = load_article_files(base)
        chunks = build_chunks(articles)
        embeddings = get_embeddings(settings)
        store = get_knowledge_store(settings)
        indexed = index_chunks(chunks, store, embeddings)
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise KnowledgeServiceError(502, f"reindex failed: {exc}") from exc
    logger.info(
        "knowledge reindex complete",
        extra={"articles": len(articles), "indexed": indexed},
    )
    return indexed


__all__ = [
    "MAX_TOP_K",
    "KnowledgeServiceError",
    "bootstrap_knowledge_base",
    "get_knowledge_retriever",
    "get_knowledge_store",
    "reindex_knowledge",
    "reset_knowledge_service",
    "search_knowledge",
]