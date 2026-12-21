"""Short-term memory — the Redis/fakeredis tier (P8-1, CLAUDE.md §7.5).

Everything in this module is **ephemeral**. It holds three things, each with
its own key namespace and its own TTL:

| What | Key | TTL |
|---|---|---|
| Conversation for one ticket | ``memory:conv:{ticket_id}`` | 24 h |
| Workflow state for one run | ``memory:wf:{ticket_id}`` | 24 h |
| Retrieval cache | ``rag:{mode}:{category}:{top_k}:{query}`` | 300 s |

The cache key is spelled out in the spec (``rag:{mode}:{category}:{top_k}:{query}``)
and :func:`build_cache_key` is the only place that builds it, so the API layer,
the knowledge service and any future caller cannot drift apart.

Design rules:

* **Never raises.** Every method swallows a Redis error and returns a
  miss/no-op, with the failure logged. Memory is an optimisation: a Redis
  outage must slow the workflow down, not fail the ticket.
* **No secrets (N7).** Callers pass text that :mod:`memory.long_term` has
  already scrubbed before it is written back to the long-term tier; short-term
  values live at most 24 hours and are never exposed by an API route.
* **No import of ``agents/``** — the graph (Phase 10) imports this, not the
  other way round.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

from backend.app.core.redis import get_redis

logger = logging.getLogger(__name__)

# ── TTLs (CLAUDE.md §7.5: short-term 24 h, cache 300 s) ──────────────────────

CONVERSATION_TTL_SECONDS = 24 * 60 * 60
WORKFLOW_TTL_SECONDS = 24 * 60 * 60
CACHE_TTL_SECONDS = 300

#: Key namespaces. The retrieval cache deliberately has NO ``memory:`` prefix
#: because the spec fixes its shape as ``rag:{mode}:{category}:{top_k}:{query}``.
CONVERSATION_PREFIX = "memory:conv:"
WORKFLOW_PREFIX = "memory:wf:"


def build_cache_key(
    mode: str, category: str | None, top_k: int, query: str
) -> str:
    """Build the retrieval cache key exactly as CLAUDE.md §7.5 spells it.

    ``rag:{mode}:{category}:{top_k}:{query}`` — the query is normalised
    (trimmed and lower-cased) and has no colon-free guarantee, so it is placed
    last: only the four fields before it are split on ``":"`` when reading back.

    Args:
        mode: Retrieval mode (``hybrid``, ``semantic``, ``keyword``). Trimmed and
            lower-cased, so ``" Hybrid "`` and ``"hybrid"`` share one entry.
        category: Optional category filter, or ``None`` for ``all``.
        top_k: Result limit — part of the key, because a different limit is a
            different answer.
        query: The user query. Trimmed and lower-cased.

    Returns:
        The cache key string.
    """
    normalised_mode = (mode or "hybrid").strip().lower()
    return (
        f"rag:{normalised_mode}:{category or 'all'}:{int(top_k)}:"
        f"{(query or '').strip().lower()}"
    )


class ShortTermMemory:
    """Facade over short-term Redis state for one process.

    Instantiate with the app's Redis client (the fake in tests and demo mode),
    or use :func:`get_short_term_memory` for the process-wide instance.
    """

    def __init__(self, client: object | None = None) -> None:
        self._client = client

    # ── Client ──────────────────────────────────────────────────────────────

    @property
    def client(self) -> object:
        """The Redis client, created on first use."""
        if self._client is None:
            self._client = get_redis()
        return self._client

    # ── Conversation ────────────────────────────────────────────────────────

    def append_message(
        self,
        ticket_id: str,
        role: str,
        content: str,
        *,
        max_messages: int = 50,
    ) -> int:
        """Append one conversation turn and return the new length.

        The list is trimmed to ``max_messages`` from the oldest end, so a
        long-running ticket cannot grow the key without bound.
        """
        if not ticket_id:
            return 0
        key = f"{CONVERSATION_PREFIX}{ticket_id}"
        entry = json.dumps({"role": role, "content": content}, ensure_ascii=False)
        try:
            # Three plain commands, not a pipeline: ``fakeredis`` does not
            # implement ``pipe()``, and the app must behave the same in demo
            # mode (fake) and in production (real Redis). A crash between them
            # leaves a longer list and no TTL, which the trim on the next
            # append and the 24-hour expiry both repair.
            self.client.rpush(key, entry)  # type: ignore[attr-defined]
            self.client.ltrim(key, -max_messages, -1)  # type: ignore[attr-defined]
            self.client.expire(key, CONVERSATION_TTL_SECONDS)  # type: ignore[attr-defined]
            return int(self.client.llen(key))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning(
                "Short-term conversation append failed",
                extra={"ticket_id": ticket_id, "key": key},
            )
            return 0

    def get_conversation(self, ticket_id: str, *, limit: int | None = None) -> list[dict[str, str]]:
        """Return the conversation for a ticket, oldest first.

        Returns ``[]`` on any Redis failure or when nothing is stored.
        """
        if not ticket_id:
            return []
        key = f"{CONVERSATION_PREFIX}{ticket_id}"
        try:
            raw: Sequence[Any] = self.client.lrange(key, 0, -1)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning(
                "Short-term conversation read failed",
                extra={"ticket_id": ticket_id, "key": key},
            )
            return []
        messages: list[dict[str, str]] = []
        for item in raw:
            parsed = _loads(item)
            if isinstance(parsed, dict) and "role" in parsed:
                messages.append({"role": str(parsed["role"]), "content": str(parsed.get("content", ""))})
        if limit is not None and limit >= 0:
            messages = messages[-limit:]
        return messages

    def clear_conversation(self, ticket_id: str) -> bool:
        """Drop the conversation for a ticket. Returns whether a key existed."""
        if not ticket_id:
            return False
        key = f"{CONVERSATION_PREFIX}{ticket_id}"
        try:
            return bool(self.client.delete(key))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning(
                "Short-term conversation delete failed",
                extra={"ticket_id": ticket_id, "key": key},
            )
            return False

    # ── Workflow state ──────────────────────────────────────────────────────

    def save_workflow_state(self, ticket_id: str, state: dict[str, Any]) -> bool:
        """Store the JSON-serialisable workflow state for a ticket.

        Non-serialisable values are dropped rather than raising: the caller
        (Phase 10) passes the LangGraph state, which holds more than JSON.
        """
        if not ticket_id:
            return False
        key = f"{WORKFLOW_PREFIX}{ticket_id}"
        try:
            payload = json.dumps(_json_safe(state), ensure_ascii=False, default=str)
            self.client.set(key, payload, ex=WORKFLOW_TTL_SECONDS)  # type: ignore[attr-defined,arg-type]
            return True
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning(
                "Short-term workflow state save failed",
                extra={"ticket_id": ticket_id, "key": key},
            )
            return False

    def get_workflow_state(self, ticket_id: str) -> dict[str, Any] | None:
        """Return the stored workflow state, or ``None`` when absent."""
        if not ticket_id:
            return None
        key = f"{WORKFLOW_PREFIX}{ticket_id}"
        try:
            raw = self.client.get(key)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning(
                "Short-term workflow state read failed",
                extra={"ticket_id": ticket_id, "key": key},
            )
            return None
        if raw is None:
            return None
        parsed = _loads(raw)
        return parsed if isinstance(parsed, dict) else None

    def clear_workflow_state(self, ticket_id: str) -> bool:
        """Drop the workflow state for a ticket."""
        if not ticket_id:
            return False
        key = f"{WORKFLOW_PREFIX}{ticket_id}"
        try:
            return bool(self.client.delete(key))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning(
                "Short-term workflow state delete failed",
                extra={"ticket_id": ticket_id, "key": key},
            )
            return False

    # ── Retrieval cache ─────────────────────────────────────────────────────

    def cache_get(self, cache_key: str) -> list[dict[str, Any]] | None:
        """Return cached evidence for ``cache_key``, or ``None`` on a miss.

        A cached-but-unparseable value is treated as a miss and deleted, so one
        corrupt entry can never wedge retrieval.
        """
        if not cache_key:
            return None
        try:
            raw = self.client.get(cache_key)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning("Retrieval cache read failed", extra={"key": cache_key})
            return None
        if raw is None:
            return None
        parsed = _loads(raw)
        if not isinstance(parsed, list):
            try:
                self.client.delete(cache_key)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - pragma: no cover, best effort
                logger.warning("Retrieval cache cleanup failed", extra={"key": cache_key})
            return None
        return parsed

    def cache_set(self, cache_key: str, value: list[dict[str, Any]]) -> bool:
        """Cache evidence for ``cache_key`` for :data:`CACHE_TTL_SECONDS`."""
        if not cache_key:
            return False
        try:
            payload = json.dumps(_json_safe(value), ensure_ascii=False, default=str)
            self.client.set(cache_key, payload, ex=CACHE_TTL_SECONDS)  # type: ignore[attr-defined,arg-type]
            return True
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning("Retrieval cache write failed", extra={"key": cache_key})
            return False

    # ── Introspection ───────────────────────────────────────────────────────

    def ttl(self, key: str) -> int:
        """Remaining TTL in seconds, ``-2`` when the key is gone, ``-1`` when
        it has no expiry, or ``-1`` on any failure."""
        try:
            return int(self.client.ttl(key))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
            logger.warning("Short-term TTL read failed", extra={"key": key})
            return -1

    def clear_all(self) -> int:
        """Delete every key this facade owns (test/demo helper).

        Only touches the two ``memory:*`` namespaces — never a shared Redis.
        """
        removed = 0
        for prefix in (CONVERSATION_PREFIX, WORKFLOW_PREFIX):
            try:
                keys: Sequence[Any] = self.client.keys(f"{prefix}*")  # type: ignore[attr-defined]
                for key in keys:
                    if isinstance(key, bytes):
                        key = key.decode("utf-8", "replace")
                    removed += int(self.client.delete(key))  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal
                logger.warning("Short-term clear_all failed", extra={"prefix": prefix})
        return removed


# ── Helpers ──────────────────────────────────────────────────────────────────


def _loads(raw: object) -> Any:
    """Decode JSON text or bytes; return ``None`` when it is not valid JSON."""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - memory is an optimisation, never fatal  # pragma: no cover — undecodable bytes
            return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _json_safe(value: object) -> object:
    """Recursively keep only JSON-friendly containers from a mapping/sequence."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


_singleton: ShortTermMemory | None = None


def get_short_term_memory() -> ShortTermMemory:
    """Return the process-wide :class:`ShortTermMemory`, built on first call."""
    global _singleton
    if _singleton is None:
        _singleton = ShortTermMemory()
    return _singleton


def reset_short_term_memory() -> None:
    """Drop the cached facade (tests swap the Redis client per test)."""
    global _singleton
    _singleton = None


__all__ = [
    "CACHE_TTL_SECONDS",
    "CONVERSATION_PREFIX",
    "CONVERSATION_TTL_SECONDS",
    "WORKFLOW_PREFIX",
    "WORKFLOW_TTL_SECONDS",
    "ShortTermMemory",
    "build_cache_key",
    "get_short_term_memory",
    "reset_short_term_memory",
]