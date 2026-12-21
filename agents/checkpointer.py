"""Checkpointer store — P10-1 (CLAUDE.md §7.3).

A LangGraph **checkpointer** writes the graph state after every node, keyed by
``thread_id``.  It is what makes three requirements possible:

* the UI polls ``GET /tickets/{id}/workflow`` every 2 s and sees the state as it
  was after the last node that finished;
* ``human_approval`` can call ``interrupt()`` and pause for hours — Phase 11
  resumes with ``Command(resume=…)`` from a stored checkpoint, not from memory;
* a restarted process picks a paused ticket back up.

Two stores, chosen by ``Settings.CHECKPOINT_DB_PATH``:

===================  =====================  ================================
``CHECKPOINT_DB_PATH``  store               when
===================  =====================  ================================
``:memory:``         :class:`InMemorySaver` tests and offline demos
any file path        ``AsyncSqliteSaver``   the running app, survives restart
===================  =====================  ================================

The factory is lazy about the SQLite driver: importing
``langgraph.checkpoint.sqlite.aio`` costs an extra dependency, and a test that
only uses ``:memory:`` should not pay for it.  If the driver is missing the app
still runs — it logs once and falls back to memory, which is the right failure
mode for a demo: a lost pause is visible, a crash on import is not.

**Nothing here is exposed.** ``thread_id`` is checkpointer internals: the API
returns the shaped ``WorkflowState`` (``backend/app/schemas/ticket.py``), never
the store's keys, and never the raw ``workflow_runs.state`` blob (contract §5).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from langgraph.checkpoint.memory import InMemorySaver

if TYPE_CHECKING:  # pragma: no cover - typing only
    from langgraph.checkpoint.base import BaseCheckpointSaver

logger = logging.getLogger(__name__)

MEMORY_PATH = ":memory:"

# Set once the in-memory fallback has been announced, so a server that runs many
# requests does not log the same warning per checkpoint.
_sqlite_warned = False


def sqlite_available() -> bool:
    """Whether the optional ``langgraph-checkpoint-sqlite`` driver is present."""
    try:
        import langgraph.checkpoint.sqlite.aio  # noqa: F401
    except ImportError:
        return False
    return True


def thread_config(thread_id: str) -> dict[str, Any]:
    """The LangGraph config one run passes: ``{"configurable": {"thread_id": …}}``.

    Kept here so the run service, the resume path and the tests all build the
    same shape from the same place.
    """
    return {"configurable": {"thread_id": thread_id}}


def thread_id_for(workflow_id: str) -> str:
    """Derive the checkpointer key for a workflow run.

    ``workflow_runs.thread_id`` is a unique ``String(64)`` column
    (``backend/app/models/entities.py``); the run id is a UUID, so the key is
    built from it directly rather than invented separately.  A resume and its
    original run must produce the same value, which is why it is a pure function
    of the workflow id.
    """
    return workflow_id


def resolve_checkpoint_path(checkpoint_db_path: str | None = None) -> str:
    """The path the store will use, defaulting to ``Settings``."""
    if checkpoint_db_path is not None:
        return checkpoint_db_path
    from backend.app.core.config import get_settings

    return get_settings().CHECKPOINT_DB_PATH


def get_checkpointer(checkpoint_db_path: str | None = None) -> BaseCheckpointSaver:
    """Return an in-process store for ``CHECKPOINT_DB_PATH``.

    Only ``:memory:`` is answerable synchronously.  A file path needs a live
    :mod:`aiosqlite` connection, and constructing one binds the current event
    loop — wrong in a sync factory, and wrong for a caller that is not inside a
    run.  Such a path therefore yields :class:`InMemorySaver` here and the
    durable saver comes from :func:`open_checkpointer`, which is what the graph
    runner uses.
    """
    global _sqlite_warned

    path = resolve_checkpoint_path(checkpoint_db_path)
    if path == MEMORY_PATH:
        return InMemorySaver()

    if not _sqlite_warned:
        _sqlite_warned = True
        logger.warning(
            "get_checkpointer() cannot open the SQLite checkpointer at %s; using an "
            "in-memory store. Run the graph inside `open_checkpointer()` to get a "
            "durable store.",
            path,
        )
    return InMemorySaver()


@asynccontextmanager
async def open_checkpointer(
    checkpoint_db_path: str | None = None,
) -> AsyncIterator[BaseCheckpointSaver]:
    """Context-managed store: the SQLite driver must be entered to be usable.

    ``AsyncSqliteSaver`` opens its connection inside ``async with``, so a run
    that needs one wraps it here.  ``:memory:`` yields a plain saver and does
    nothing.

    ::

        async with open_checkpointer() as saver:
            graph = build_graph(checkpointer=saver)
            await graph.ainvoke(state, thread_config(thread_id))
    """
    path = resolve_checkpoint_path(checkpoint_db_path)
    if path == MEMORY_PATH:
        yield InMemorySaver()
        return

    try:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    except ImportError:
        logger.warning(
            "langgraph-checkpoint-sqlite is not installed; using an in-memory "
            "checkpointer for this run."
        )
        yield InMemorySaver()
        return

    async with AsyncSqliteSaver.from_conn_string(path) as saver:
        yield saver


__all__ = [
    "MEMORY_PATH",
    "get_checkpointer",
    "open_checkpointer",
    "resolve_checkpoint_path",
    "sqlite_available",
    "thread_config",
    "thread_id_for",
]