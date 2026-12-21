"""CloudDesk RAG pipeline (CLAUDE.md §8) — Phase 5.

Layer rules (CLAUDE.md §4.2): this package chunks, indexes, and retrieves
knowledge; it MUST NOT know about tickets. It may read ``backend/app`` config
and models, but never repositories or agents.

Task split inside the phase:

- **P5-1:** ``rag.loaders`` — parse ``sample_data/knowledge_base/*.md``
  into :class:`~rag.loaders.KBArticle`, and ``rag.chunking`` — split articles
  into prefixed 900/150 chunks (:class:`~rag.chunking.KBChunk`).
- **P5-2:** ``rag.embeddings`` (FakeEmbeddings protocol +
  factory), ``rag.vector_store`` (``VectorStoreService`` protocol +
  in-memory implementation + factory).
- **P5-3 (this branch):** ``rag.retriever`` (semantic ∪ keyword → RRF →
  rerank → one hit per article, ``Evidence`` results).
- **P5-4:** ``rag.ingest`` command and the knowledge API routes.
"""

from __future__ import annotations

from rag.chunking import CHUNK_OVERLAP, CHUNK_SIZE, KBChunk, chunk_article
from rag.embeddings import Embeddings, FakeEmbeddings, get_embeddings
from rag.loaders import KBArticle, load_article_files
from rag.retriever import (
    DEFAULT_LIMIT,
    Evidence,
    FusedHit,
    HybridRetriever,
    KeywordIndex,
    get_retriever,
    heuristic_rerank,
    one_per_article,
    reciprocal_rank_fusion,
)
from rag.vector_store import (
    Document,
    InMemoryVectorStore,
    SearchHit,
    VectorStoreService,
    get_vector_store,
)

__all__ = [
    "CHUNK_OVERLAP",
    "CHUNK_SIZE",
    "DEFAULT_LIMIT",
    "Document",
    "Embeddings",
    "Evidence",
    "FakeEmbeddings",
    "FusedHit",
    "HybridRetriever",
    "InMemoryVectorStore",
    "KBArticle",
    "KBChunk",
    "KeywordIndex",
    "SearchHit",
    "VectorStoreService",
    "chunk_article",
    "get_embeddings",
    "get_retriever",
    "get_vector_store",
    "heuristic_rerank",
    "load_article_files",
    "one_per_article",
    "reciprocal_rank_fusion",
]