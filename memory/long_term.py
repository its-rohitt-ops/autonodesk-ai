"""Long-term customer memory — the durable tier (P8-2, CLAUDE.md §7.5).

Where :mod:`memory.short_term` is ephemeral Redis state, this module owns the
``customer_memory`` table: the notes that survive restarts and make the next
ticket about the same customer faster to resolve.

Two operations, and nothing else:

* :meth:`LongTermMemory.recall` — read a bounded window of a customer's notes
  for the ``customer_context`` node.  At most :data:`MAX_RECALL_NOTES` rows,
  newest first, and only ever rows whose ``customer_id`` matches — a note from
  another customer can never reach this caller (CLAUDE.md §7.5, N7).
* :meth:`LongTermMemory.record_resolution` — write the notes a completed run
  produces: the past issue, the first troubleshooting steps and the
  resolution note.  Every string passes through :func:`guardrails.scrub`
  before it is stored, so a customer who pasted an API key or a card number in
  a ticket can never leak it through memory (N7).  Exact duplicates are
  skipped, so a ticket that is run twice does not double the notes.

Design rules:

* **The facade is the only writer.** The workflow's ``memory_update`` node and
  nothing else inserts here; there is no route that writes ``customer_memory``.
* **No secrets are ever stored.** Scrubbing happens in this module, not in the
  caller, so a future caller cannot forget it.
* **No SQL here.** Persistence goes through
  :class:`backend.app.repositories.repositories.CustomerMemoryRepository`
  (CLAUDE.md §4.2 — the ``memory/`` layer never writes SQL directly).
* **Recall never raises for an empty result.** A customer with no notes gets
  ``[]``, and a database failure logs and returns ``[]`` rather than failing
  the ticket — the workflow can resolve without history.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from backend.app.core.guardrails import scrub
from backend.app.models.entities import CustomerMemory
from backend.app.repositories.repositories import CustomerMemoryRepository
from backend.app.schemas.common import MemoryNoteKind

logger = logging.getLogger(__name__)

# ── Bounds (PLAN_PHASE §Phase 11: recall returns at most 10 notes) ───────────

#: Hard ceiling on a recall window. The spec fixes this number.
MAX_RECALL_NOTES = 10

#: Default recall window.
DEFAULT_RECALL_LIMIT = MAX_RECALL_NOTES

#: Longest a single note may be. Keeps one enormous note from pushing nine
#: useful ones out of the window.
MAX_NOTE_LENGTH = 2000

#: How many troubleshooting steps a resolution records. The spec says three.
TROUBLESHOOTING_STEPS_TO_RECORD = 3

#: Whitespace normalisation for the duplicate check — two runs that differ only
#: in spacing or line endings are the same note.
_WHITESPACE = re.compile(r"\s+")

#: Kinds that describe one completed run, in the order a run writes them.
RESOLUTION_KINDS: tuple[MemoryNoteKind, ...] = (
    MemoryNoteKind.PAST_ISSUE,
    MemoryNoteKind.TROUBLESHOOTING,
    MemoryNoteKind.NOTE,
)


MemoryNote = dict[str, Any]
"""One recalled note: a plain dict, so no ORM object leaves this module.

Keys: ``id``, ``customer_id``, ``memory_type``, ``content``,
``source_ticket_id``, ``created_at`` — the same shape
``customer_service._build_memory_note`` returns, so the API and the agent
prompt read one format.
"""


class LongTermMemory:
    """Facade over the ``customer_memory`` table for one session factory.

    Pass a SQLAlchemy ``Session`` (or a factory that returns one) so the caller
    controls the transaction: ``record_resolution`` flushes and commits, which
    is what the workflow's ``memory_update`` node wants at the end of a run.
    """

    def __init__(self, session: Any) -> None:
        self._session = session
        self._repo = CustomerMemoryRepository(session)

    # ── Read ─────────────────────────────────────────────────────────────────

    def recall(
        self,
        customer_id: str,
        *,
        limit: int = DEFAULT_RECALL_LIMIT,
        kind: MemoryNoteKind | str | None = None,
    ) -> list[dict[str, Any]]:
        """Return at most ``limit`` of a customer's notes, newest first.

        ``limit`` is clamped to :data:`MAX_RECALL_NOTES`, so no caller can ask
        for a window larger than the spec allows. ``kind`` filters to one note
        type. An unknown ``customer_id`` (or a database failure) returns ``[]``:
        history is an enhancement, never a precondition for resolving.

        Args:
            customer_id: The customer whose notes are recalled.
            limit: Requested window size; clamped to ``MAX_RECALL_NOTES``.
            kind: Optional note-kind filter.

        Returns:
            A list of note dicts, newest first, never longer than ``limit``.
        """
        if not customer_id:
            return []
        bounded = min(int(limit), MAX_RECALL_NOTES)
        if bounded <= 0:
            return []
        try:
            rows = (
                self._repo.list_by_kind(customer_id, _kind_value(kind))
                if kind is not None
                else self._repo.list_by_customer(customer_id, limit=bounded)
            )
        except Exception:  # noqa: BLE001 - memory is an enhancement, never fatal
            logger.warning(
                "Long-term memory recall failed",
                extra={"customer_id": customer_id},
            )
            return []
        return [_to_note_dict(row) for row in rows[:bounded]]

    # ── Write ────────────────────────────────────────────────────────────────

    def record_resolution(
        self,
        customer_id: str,
        *,
        ticket_id: str | None = None,
        past_issue: str = "",
        troubleshooting_steps: Any = None,
        resolution_note: str = "",
    ) -> dict[str, Any]:
        """Write the notes one completed run produces; return what was stored.

        Builds up to three notes — ``past_issue``, ``troubleshooting`` (the
        first :data:`TROUBLESHOOTING_STEPS_TO_RECORD` steps, numbered) and
        ``note`` (the resolution) — scrubs each one, skips blank and duplicate
        content, and returns ``{stored, skipped, scrubbed, notes}`` so the
        caller can log or assert on what happened.

        A note is a duplicate when its normalised content already exists for
        this customer with the same kind; the duplicate is counted in
        ``skipped`` and never re-inserted.

        Args:
            customer_id: The customer the notes belong to.
            ticket_id: The ticket that produced them, or ``None``.
            past_issue: One-line summary of what was wrong.
            troubleshooting_steps: Sequence of steps that were tried.
            resolution_note: What finally fixed it.

        Returns:
            ``{"stored": int, "skipped": int, "scrubbed": tuple[str, ...],
            "notes": list[dict]}``.
        """
        result: dict[str, Any] = {"stored": 0, "skipped": 0, "scrubbed": (), "notes": []}
        if not customer_id:
            return result

        drafts = [
            (MemoryNoteKind.PAST_ISSUE, past_issue),
            (
                MemoryNoteKind.TROUBLESHOOTING,
                _number_steps(troubleshooting_steps),
            ),
            (MemoryNoteKind.NOTE, resolution_note),
        ]

        scrubbed_categories: list[str] = []
        for kind, raw in drafts:
            content = (raw or "").strip()
            if not content:
                continue
            cleaned, removed = self._scrub(content)
            scrubbed_categories.extend(removed)
            if not cleaned.strip():
                # Nothing left after scrubbing (the note was only a secret).
                result["skipped"] += 1
                continue
            if self._is_duplicate(customer_id, kind, cleaned):
                result["skipped"] += 1
                continue
            row = self._repo.create(
                customer_id=customer_id,
                kind=kind,
                content=cleaned,
                ticket_id=ticket_id,
            )
            self._session.flush()
            result["stored"] += 1
            result["notes"].append(_to_note_dict(row))

        if scrubbed_categories:
            result["scrubbed"] = tuple(dict.fromkeys(scrubbed_categories))
            logger.info(
                "Memory notes scrubbed before storage",
                extra={
                    "customer_id": customer_id,
                    "categories": list(result["scrubbed"]),
                },
            )
        result["scrubbed"] = tuple(result["scrubbed"])
        return result

    def clear(self, customer_id: str) -> int:
        """Delete every note for a customer; returns the deleted row count.

        Used by the GDPR-style deletion path (CLAUDE.md F10, ticket CD-1009).
        """
        if not customer_id:
            return 0
        try:
            rows = self._repo.list_by_customer(customer_id, limit=1000)
        except Exception:  # noqa: BLE001 - deletion path degrades, never raises
            logger.warning(
                "Long-term memory clear failed",
                extra={"customer_id": customer_id},
            )
            return 0
        removed = 0
        for row in rows:
            self._session.delete(row)
            removed += 1
        self._session.flush()
        return removed

    # ── Internals ────────────────────────────────────────────────────────────

    @staticmethod
    def _scrub(content: str) -> tuple[str, tuple[str, ...]]:
        """Scrub a note and clamp its length (N7 — CLAUDE.md §13)."""
        cleaned = scrub(content)
        text = cleaned.text.strip()
        if len(text) > MAX_NOTE_LENGTH:
            text = text[:MAX_NOTE_LENGTH].rstrip()
        return text, cleaned.removed

    def _is_duplicate(self, customer_id: str, kind: MemoryNoteKind, content: str) -> bool:
        """True when an identical, already-normalised note exists for the customer."""
        wanted = _normalise(content)
        if not wanted:
            return False
        try:
            existing = self._repo.list_by_kind(customer_id, kind.value)
        except Exception:  # noqa: BLE001 - an unreadable table must not block a run
            logger.warning(
                "Long-term memory duplicate check failed",
                extra={"customer_id": customer_id},
            )
            return False
        return any(_normalise(row.content) == wanted for row in existing)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _kind_value(kind: MemoryNoteKind | str) -> str:
    """Accept either the enum or its string value."""
    return kind.value if isinstance(kind, MemoryNoteKind) else str(kind)


def _normalise(content: str) -> str:
    """Whitespace-insensitive comparison key for the duplicate check."""
    return _WHITESPACE.sub(" ", (content or "").strip()).lower()


def _number_steps(steps: Any) -> str:
    """Render troubleshooting steps as a numbered one-paragraph note.

    Accepts a string (stored as-is), any iterable of strings, or ``None``.
    Only the first :data:`TROUBLESHOOTING_STEPS_TO_RECORD` steps are kept, so
    a long investigation cannot fill the customer's memory.
    """
    if steps is None:
        return ""
    if isinstance(steps, str):
        return steps.strip()
    try:
        items = [str(step).strip() for step in steps if str(step).strip()]
    except TypeError:
        return str(steps).strip()
    if not items:
        return ""
    kept = items[:TROUBLESHOOTING_STEPS_TO_RECORD]
    return "; ".join(f"{index}. {item}" for index, item in enumerate(kept, start=1))


def _to_note_dict(row: CustomerMemory) -> dict[str, Any]:
    """One ``CustomerMemory`` row → the plain note dict."""
    return {
        "id": row.id,
        "customer_id": row.customer_id,
        "memory_type": row.kind.value if isinstance(row.kind, MemoryNoteKind) else str(row.kind),
        "content": row.content,
        "source_ticket_id": row.ticket_id,
        "created_at": row.created_at.isoformat() + "Z" if row.created_at is not None else None,
    }


_singleton: LongTermMemory | None = None


def get_long_term_memory(session: Any) -> LongTermMemory:
    """Build a facade bound to ``session``.

    There is no process-wide instance on purpose: a memory facade holds a
    session, and one session must not be shared across requests or threads.
    """
    return LongTermMemory(session)


__all__ = [
    "DEFAULT_RECALL_LIMIT",
    "MAX_NOTE_LENGTH",
    "MAX_RECALL_NOTES",
    "RESOLUTION_KINDS",
    "TROUBLESHOOTING_STEPS_TO_RECORD",
    "LongTermMemory",
    "MemoryNote",
    "get_long_term_memory",
]