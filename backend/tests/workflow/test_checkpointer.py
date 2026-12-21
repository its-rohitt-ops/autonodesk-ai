"""Checkpointer store — P10-1 tests.

Covers (CLAUDE.md §7.3): ``InMemorySaver`` when ``CHECKPOINT_DB_PATH=:memory:``
(tests), ``AsyncSqliteSaver`` on a file; a store keyed by ``thread_id`` holds
state after every node, so a paused graph can be resumed; ``thread_id`` is a pure
function of the workflow id and never leaks into the API shape.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, StateGraph

from agents.checkpointer import (
    MEMORY_PATH,
    get_checkpointer,
    open_checkpointer,
    resolve_checkpoint_path,
    sqlite_available,
    thread_config,
    thread_id_for,
)
from agents.state import SupportState, initial_state

pytestmark = pytest.mark.integration


# ── Fake nodes: record what reached the store ──────────────────────────────


def _node(name: str):
    async def run(state):
        return {
            "completed_nodes": [name],
            "current_node": name,
            "token_usage": {"prompt_tokens": 1},
        }

    return run


def _two_node_graph(checkpointer: BaseCheckpointSaver):
    graph = StateGraph(SupportState)
    graph.add_node("understand_ticket", _node("understand_ticket"))
    graph.add_node("classify_severity", _node("classify_severity"))
    graph.add_edge("understand_ticket", "classify_severity")
    graph.add_edge("classify_severity", END)
    graph.set_entry_point("understand_ticket")
    return graph.compile(checkpointer=checkpointer)


# ── Store selection ────────────────────────────────────────────────────────


class TestStoreSelection:
    """``CHECKPOINT_DB_PATH`` decides the store (CLAUDE.md §7.3)."""

    def test_memory_path_gives_an_in_memory_saver(self) -> None:
        assert isinstance(get_checkpointer(MEMORY_PATH), InMemorySaver)

    def test_default_settings_path_resolves(self) -> None:
        # The harness pins CHECKPOINT_DB_PATH to a per-test tmp_path file, so the
        # default is a durable file store rather than :memory:.
        assert resolve_checkpoint_path() != MEMORY_PATH
        assert Path(resolve_checkpoint_path()).name == "checkpoints.db"

    def test_explicit_path_overrides_settings(self, settings_factory) -> None:
        assert resolve_checkpoint_path("/tmp/other.db") == "/tmp/other.db"

    def test_sqlite_driver_is_installed(self) -> None:
        # A missing driver is a real configuration fault, not an expected path.
        assert sqlite_available() is True

    def test_sync_factory_does_not_open_a_file_connection(self) -> None:
        # Constructing an aiosqlite connection binds an event loop, so the sync
        # factory refuses and the durable store comes from open_checkpointer.
        assert isinstance(get_checkpointer("./data/checkpoints.db"), InMemorySaver)

    async def test_file_path_gives_async_sqlite_saver(self, tmp_path: Path) -> None:
        async with open_checkpointer(str(tmp_path / "checkpoints.db")) as saver:
            assert isinstance(saver, AsyncSqliteSaver)

    async def test_memory_context_yields_in_memory_saver(self) -> None:
        async with open_checkpointer(MEMORY_PATH) as saver:
            assert isinstance(saver, InMemorySaver)

    async def test_uses_settings_when_no_path_is_given(self) -> None:
        # The harness value is a per-test tmp file; the context manager honours it.
        expected = Path(resolve_checkpoint_path())
        async with open_checkpointer() as saver:
            assert isinstance(saver, AsyncSqliteSaver)
        assert expected.exists()


# ── thread_id ──────────────────────────────────────────────────────────────


class TestThreadId:
    """The store key, and the config shape that carries it."""

    def test_thread_id_is_a_pure_function_of_the_workflow_id(self) -> None:
        # A resume must derive the same key as the run it continues.
        assert thread_id_for("run-abc") == thread_id_for("run-abc")

    def test_thread_id_is_unique_per_workflow(self) -> None:
        assert thread_id_for("run-a") != thread_id_for("run-b")

    def test_thread_id_fits_the_column(self) -> None:
        # workflow_runs.thread_id is String(64).
        assert len(thread_id_for("a" * 36)) <= 64

    def test_thread_config_shape(self) -> None:
        assert thread_config("run-a") == {"configurable": {"thread_id": "run-a"}}


# ── Persistence ────────────────────────────────────────────────────────────


class TestPersistence:
    """State is saved after every node, keyed by thread_id."""

    async def test_state_is_stored_under_the_thread(self) -> None:
        saver = InMemorySaver()
        app = _two_node_graph(saver)
        await app.ainvoke(initial_state("t-1", "CD-1001"), thread_config("w-1"))

        snapshot = await saver.aget_tuple(thread_config("w-1"))
        assert snapshot is not None
        assert snapshot.checkpoint["channel_values"]["completed_nodes"] == [
            "understand_ticket",
            "classify_severity",
        ]

    async def test_reducers_apply_across_nodes_before_storage(self) -> None:
        saver = InMemorySaver()
        app = _two_node_graph(saver)
        state = initial_state("t-1", "CD-1001")
        await app.ainvoke(state, thread_config("w-1"))

        snapshot = await saver.aget_tuple(thread_config("w-1"))
        values = snapshot.checkpoint["channel_values"]
        assert values["token_usage"]["prompt_tokens"] == 2

    async def test_threads_do_not_see_each_other(self) -> None:
        saver = InMemorySaver()
        app = _two_node_graph(saver)
        await app.ainvoke(initial_state("t-1"), thread_config("w-1"))

        assert await saver.aget_tuple(thread_config("w-2")) is None

    async def test_a_new_run_overwrites_its_own_thread(self) -> None:
        saver = InMemorySaver()
        app = _two_node_graph(saver)
        await app.ainvoke(initial_state("t-1"), thread_config("w-1"))
        await app.ainvoke(initial_state("t-9"), thread_config("w-1"))

        snapshot = await saver.aget_tuple(thread_config("w-1"))
        assert snapshot.checkpoint["channel_values"]["ticket_id"] == "t-9"

    async def test_sqlite_store_survives_a_new_connection(self, tmp_path: Path) -> None:
        # What makes a paused workflow resumable after a restart: the file, not
        # the process, holds the state.
        path = str(tmp_path / "checkpoints.db")
        async with open_checkpointer(path) as saver:
            app = _two_node_graph(saver)
            await app.ainvoke(initial_state("t-1"), thread_config("w-1"))

        async with open_checkpointer(path) as reopened:
            snapshot = await reopened.aget_tuple(thread_config("w-1"))
            assert snapshot is not None
            assert snapshot.checkpoint["channel_values"]["ticket_id"] == "t-1"

    async def test_sqlite_store_writes_its_own_database(self, tmp_path: Path) -> None:
        path = tmp_path / "checkpoints.db"
        async with open_checkpointer(str(path)):
            pass
        # The driver creates the file (and its tables) on setup.
        assert path.exists()

    async def test_a_resumed_graph_reads_the_stored_state(self) -> None:
        # Phase 11 resumes with Command(resume=…); this is the read it depends on.
        saver = InMemorySaver()
        app = _two_node_graph(saver)
        await app.ainvoke(initial_state("t-1"), thread_config("w-1"))
        stored = await app.aget_state(thread_config("w-1"))
        assert stored.values["completed_nodes"] == [
            "understand_ticket",
            "classify_severity",
        ]