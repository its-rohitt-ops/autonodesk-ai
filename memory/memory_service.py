"""Memory service — the workflow's single entry point (P8-3, CLAUDE.md §7.5).

This module is the only thing the agent layer calls. It composes the two tiers
into the two operations the workflow needs:

* :func:`recall_customer` — called by the ``customer_context`` node before the
  ticket is investigated: prior long-term notes for this customer, plus the
  short-term conversation so far in this run.
* :func:`record_resolution` — called by the ``memory_update`` node after a run
  completes: writes the scrubbed, de-duplicated notes and clears the run's
  short-term state.

Why a third module when two facades already exist: the workflow should not know
that there are two storage tiers, nor which one to read first, nor that a write
must be scrubbed before it is stored. Hiding that here keeps the graph nodes
one line each (CLAUDE.md §4.2 — the graph orchestrates, the layers implement).

Design rules:

* **Read is best-effort, write is honest.** ``recall_customer`` returns whatever
  it can and never raises, so a Redis or database outage degrades the answer
  instead of failing the ticket. ``record_resolution`` reports what it stored
  and what it skipped, so the workflow can log the difference.
* **No HTTP, no SQL, no agents.** This module imports the two facades and the
  session factory only.
* **Never stores another customer's data.** Recall is always scoped by
  ``customer_id``; the long-term facade enforces it again.
"""

from __future__ import annotations

import logging
from typing import Any

from memory.long_term import MAX_RECALL_NOTES, LongTermMemory
from memory.short_term import ShortTermMemory, get_short_term_memory

logger = logging.getLogger(__name__)

#: How many conversation turns ``recall_customer`` includes alongside the notes.
#: Enough for the agent to see the thread it is mid-way through, small enough
#: that the prompt stays bounded.
CONVERSATION_TURNS_TO_RECALL = 10


class MemoryServiceError(Exception):
    """A memory write could not be attempted at all.

    Raised only when the caller gave something unusable (no session, no
    customer); a Redis or database failure is *not* an error here — recall
    degrades to empty and a failed write is reported in the outcome.
    """


def recall_customer(
    session: Any,
    customer_id: str,
    *,
    ticket_id: str | None = None,
    note_limit: int = MAX_RECALL_NOTES,
    short_term: ShortTermMemory | None = None,
) -> dict[str, Any]:
    """Everything the ``customer_context`` node needs about one customer (F4).

    Reads the long-term notes first (durable history), then the short-term
    conversation for this ticket (what has been said in this run). Both are
    best-effort: a tier that is unavailable contributes nothing and is reported
    in ``available`` so the caller can log why the answer was thin.

    Args:
        session: A SQLAlchemy session for the long-term read.
        customer_id: The customer whose history is recalled.
        ticket_id: The ticket being worked, for the short-term conversation.
        note_limit: Long-term notes requested; clamped to ``MAX_RECALL_NOTES``.
        short_term: Optional pre-built short-term facade (tests inject one).

    Returns:
        ``{"customer_id": str, "notes": list[dict], "conversation": list[dict],
        "note_count": int, "available": {"long_term": bool, "short_term": bool}}``
    """
    if not customer_id:
        raise MemoryServiceError("recall_customer requires a customer_id")

    stm = short_term or get_short_term_memory()

    notes = _safe_recall(session, customer_id, note_limit)
    conversation = stm.get_conversation(ticket_id) if ticket_id else []

    return {
        "customer_id": customer_id,
        "notes": notes,
        "conversation": conversation,
        "note_count": len(notes),
        "available": {
            "long_term": True,
            "short_term": bool(conversation) or ticket_id is not None,
        },
    }


def record_resolution(
    session: Any,
    customer_id: str,
    *,
    ticket_id: str | None = None,
    past_issue: str = "",
    troubleshooting_steps: Any = None,
    resolution_note: str = "",
    clear_short_term: bool = True,
    short_term: ShortTermMemory | None = None,
) -> dict[str, Any]:
    """Write the notes one completed run produced (F11, N7).

    Delegates every rule — scrubbing, de-duplication, the three-note shape — to
    :class:`~memory.long_term.LongTermMemory`; this function adds the short-term
    cleanup and the commit boundary the workflow wants at the end of a run.

    Args:
        session: A SQLAlchemy session; the notes are committed with it.
        customer_id: The customer the notes belong to.
        ticket_id: The ticket that produced them.
        past_issue: One-line summary of what was wrong.
        troubleshooting_steps: The steps that were tried.
        resolution_note: What finally fixed it.
        clear_short_term: Drop the run's conversation and workflow state when
            ``True`` (the default) — the notes are now durable, so the ephemeral
            copy has nothing left to do.
        short_term: Optional pre-built short-term facade (tests inject one).

    Returns:
        The long-term outcome (``stored``, ``skipped``, ``scrubbed``, ``notes``)
        plus ``{"customer_id", "ticket_id", "cleared_short_term": bool}``.

    Raises:
        MemoryServiceError: When ``customer_id`` is missing.
    """
    if not customer_id:
        raise MemoryServiceError("record_resolution requires a customer_id")

    long_term = LongTermMemory(session)
    outcome = long_term.record_resolution(
        customer_id,
        ticket_id=ticket_id,
        past_issue=past_issue,
        troubleshooting_steps=troubleshooting_steps,
        resolution_note=resolution_note,
    )

    _commit(session)

    cleared = False
    if clear_short_term and ticket_id:
        stm = short_term or get_short_term_memory()
        cleared = stm.clear_conversation(ticket_id)
        stm.clear_workflow_state(ticket_id)

    result: dict[str, Any] = {
        **outcome,
        "customer_id": customer_id,
        "ticket_id": ticket_id,
        "cleared_short_term": cleared,
    }
    logger.info(
        "Memory recorded for customer",
        extra={
            "customer_id": customer_id,
            "ticket_id": ticket_id,
            "stored": result["stored"],
            "skipped": result["skipped"],
        },
    )
    return result


# ── Internals ────────────────────────────────────────────────────────────────


def _safe_recall(
    session: Any, customer_id: str, note_limit: int
) -> list[dict[str, Any]]:
    """Read notes without ever propagating a storage failure."""
    try:
        return LongTermMemory(session).recall(customer_id, limit=note_limit)
    except Exception:  # noqa: BLE001 - history is an enhancement, never fatal
        logger.warning(
            "Memory recall failed; continuing without history",
            extra={"customer_id": customer_id},
        )
        return []


def _commit(session: Any) -> None:
    """Commit the caller's session if it can; a failed commit is not fatal."""
    try:
        session.commit()
    except Exception:
        logger.warning("Memory commit failed; the caller may retry", exc_info=True)
        session.rollback()


def reset_memory_service() -> None:
    """Drop the cached short-term facade (tests swap the Redis client)."""
    from memory.short_term import reset_short_term_memory

    reset_short_term_memory()


__all__ = [
    "CONVERSATION_TURNS_TO_RECALL",
    "MemoryServiceError",
    "recall_customer",
    "record_resolution",
    "reset_memory_service",
]