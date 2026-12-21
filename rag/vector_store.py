"""Vector store — Phase 5, P5-2 (CLAUDE.md §8).

Protocol :class:`VectorStoreService` (``add_documents, search, delete, count,
health``) with one implementation per configured backend, chosen by
``Settings.VECTOR_STORE``:

- ``memory`` (default) → :class:`InMemoryVectorStore`: a dict + cosine
  search, in-process, no port, no service.  This is what the offline demo
  (F14) and every test run on.
- ``qdrant`` → :class:`QdrantVectorStore` shape, **not implemented yet**
  (lands with the cloud deployment); :func:`get_vector_store` raises
  ``ValueError`` naming the gap instead of failing at query time.

Nothing else in the codebase knows which store it got — the rest of ``rag/``
and the P5-4 API talk only to the protocol.

Upsert semantics: :meth:`VectorStoreService.add_documents` replaces by chunk
id, so reindexing (P5-4) never duplicates a chunk — the stable ``kb://`` ids
from P5-1 make that possible.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from backend.app.core.config import Settings, get_settings
from rag.embeddings import Embeddings, get_embeddings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Document:
    """One indexed chunk: a fingerprint plus the metadata retrieval needs.

    ``text`` is shown as the evidence snippet; ``metadata`` carries the
    ``kb://`` source, title, heading, category and tags so the P5-3 retriever
    can filter and cite without a second lookup.
    """

    id: str
    text: str
    embedding: list[float]
    metadata: dict[str, object]


@dataclass(frozen=True)
class SearchHit:
    """One search result: the document and its similarity score (0..1)."""

    document: Document
    score: float


@runtime_checkable
class VectorStoreService(Protocol):
    """What every vector-store backend must offer (CLAUDE.md §8)."""

    def add_documents(self, documents: list[Document]) -> int:
        """Upsert documents by id; returns the store size after the call."""
        ...

    def search(self, query_embedding: list[float], *, limit: int = 5) -> list[SearchHit]:
        """Most similar documents first (cosine similarity)."""
        ...

    def delete(self, ids: list[str]) -> int:
        """Remove documents by id; returns how many were actually removed."""
        ...

    def count(self) -> int:
        """Number of indexed documents."""
        ...

    def health(self) -> bool:
        """True when the backend is usable."""
        ...


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity of two equal-length vectors (0.0 when either is zero)."""
    if len(a) != len(b):
        raise ValueError("vectors must have the same dimension")
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class InMemoryVectorStore:
    """Dict-backed vector store for the offline demo (``VECTOR_STORE=memory``).

    Stores documents in insertion order; ``search`` is a linear cosine scan —
    fine for the KB's few dozen chunks and honest about its limits.  All
    public methods validate dimensions eagerly so a misconfigured
    ``EMBEDDING_DIMENSIONS`` fails at add/search time with a clear message,
    never as a silent wrong answer.
    """

    def __init__(self, embeddings: Embeddings) -> None:
        self._embeddings = embeddings
        self._documents: dict[str, Document] = {}

    @property
    def embeddings(self) -> Embeddings:
        """The provider used to check document dimensions."""
        return self._embeddings

    def add_documents(self, documents: list[Document]) -> int:
        """Upsert by id (replace, never duplicate); returns the store size.

        Raises :class:`ValueError` when a document's vector length does not
        match the embedding provider's dimension — the collection is one
        dimension or it is not a collection.
        """
        for doc in documents:
            if len(doc.embedding) != self._embeddings.dimensions:
                raise ValueError(
                    f"document {doc.id!r} has {len(doc.embedding)} dims, "
                    f"expected {self._embeddings.dimensions} "
                    "(EMBEDDING_DIMENSIONS must match the indexed collection)"
                )
            self._documents[doc.id] = doc
        return len(self._documents)

    def search(self, query_embedding: list[float], *, limit: int = 5) -> list[SearchHit]:
        """Cosine-scan every document; returns the top ``limit`` hits.

        Empty query vectors (all zeros) match nothing — similarity is 0 —
        so the caller gets ``[]`` instead of arbitrary articles.
        """
        if limit <= 0:
            return []
        if len(query_embedding) != self._embeddings.dimensions:
            raise ValueError(
                f"query has {len(query_embedding)} dims, "
                f"expected {self._embeddings.dimensions}"
            )
        hits = [
            SearchHit(document=doc, score=cosine_similarity(query_embedding, doc.embedding))
            for doc in self._documents.values()
        ]
        hits.sort(key=lambda hit: (-hit.score, hit.document.id))
        return [hit for hit in hits[:limit] if hit.score > 0.0]

    def delete(self, ids: list[str]) -> int:
        """Remove documents by id; returns how many existed."""
        removed = 0
        for doc_id in ids:
            if self._documents.pop(doc_id, None) is not None:
                removed += 1
        return removed

    def count(self) -> int:
        """Number of indexed documents."""
        return len(self._documents)

    def documents(self) -> list[Document]:
        """Every indexed document, in insertion order.

        The read side the retriever's keyword path builds its BM25 index
        from — one source of truth, so the two paths never disagree about
        what exists (Phase 5 infra rule).
        """
        return list(self._documents.values())

    def health(self) -> bool:
        """The in-process store is always usable."""
        return True


def get_vector_store(settings: Settings | None = None, embeddings: Embeddings | None = None) -> VectorStoreService:
    """Return the configured store backend (dual-mode, like Redis in P3-3).

    ``memory`` (blank or ``memory``) → :class:`InMemoryVectorStore`, no
    configuration needed.  ``qdrant`` → :class:`ValueError` until the cloud
    adapter lands; naming the config at startup, not at query time.
    """
    settings = settings or get_settings()
    backend = settings.VECTOR_STORE.strip().lower()
    provider = embeddings or get_embeddings(settings)

    if backend in ("", "memory"):
        logger.debug("Using in-memory vector store")
        return InMemoryVectorStore(provider)

    if backend == "qdrant":
        msg = (
            "VECTOR_STORE=qdrant is not implemented yet (the Qdrant adapter "
            "lands with the cloud deployment); use VECTOR_STORE=memory"
        )
        raise ValueError(msg)

    msg = f"unknown VECTOR_STORE: {settings.VECTOR_STORE!r} (expected 'memory' or 'qdrant')"
    raise ValueError(msg)


__all__ = [
    "Document",
    "InMemoryVectorStore",
    "SearchHit",
    "VectorStoreService",
    "cosine_similarity",
    "get_vector_store",
]