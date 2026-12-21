"""CloudDesk memory layer (CLAUDE.md §7.5) — Phase 8.

Two tiers, two facades, one rule: **nothing outside this package writes
memory.**

- **P8-1:** :mod:`memory.short_term` — the short-term tier (Redis / fakeredis):
  the per-ticket conversation, the workflow state, and the retrieval cache.
  Everything here expires: 24 hours by default, 300 seconds for the cache.
- **P8-2:** :mod:`memory.long_term` — the long-term tier (``customer_memory``):
  scrubbed, de-duplicated notes that survive forever.
- **P8-3:** :mod:`memory.memory_service` — the one entry point the workflow
  calls (:func:`~memory.memory_service.recall_customer` and
  :func:`~memory.memory_service.record_resolution`).

Layer rules (CLAUDE.md §4.2): this package may read ``backend/app`` config,
models and repositories, but it never imports ``agents/``, never talks HTTP,
and never stores a secret (N7).
"""

from __future__ import annotations

from memory.long_term import (
    MAX_RECALL_NOTES,
    LongTermMemory,
    get_long_term_memory,
)
from memory.short_term import (
    CACHE_TTL_SECONDS,
    CONVERSATION_TTL_SECONDS,
    WORKFLOW_TTL_SECONDS,
    ShortTermMemory,
    build_cache_key,
    get_short_term_memory,
)

__all__ = [
    "CACHE_TTL_SECONDS",
    "CONVERSATION_TTL_SECONDS",
    "MAX_RECALL_NOTES",
    "WORKFLOW_TTL_SECONDS",
    "LongTermMemory",
    "ShortTermMemory",
    "build_cache_key",
    "get_long_term_memory",
    "get_short_term_memory",
]