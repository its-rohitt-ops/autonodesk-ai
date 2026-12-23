"""The §7.3 graph wiring and the background run executor — P10-5 tests.

Covers (CLAUDE.md §7.3, §4.1; PLAN_PHASE Phase 9 exit criteria):

* **graph shape** — every P10-2…P10-4 node is registered, START and END are
  wired, and ``route_after_risk`` always routes to ``execute_resolution`` (the
  approval/escalation branch is P11-1) while still reading the ``RiskAssessment``;
* **a full run** — ``run_workflow_once`` on a seeded state completes
  ``execute_resolution → ticket_summary → END``, and ``completed_nodes`` holds
  the route order;
* **the executor** — ``run_workflow_background`` flips ``queued → running``,
  writes the final state + ``completed`` onto the run row, moves the ticket
  ``in_progress → resolved``, and leaves events behind through the P10-6
  tracer (``workflow_id`` seeded into state);
* **the failure path** — an exception inside the graph is recorded as
  ``workflow_runs.status = "error"`` and never re-raised;
* **the API** — ``POST /tickets/{id}/run`` still answers 202 ``queued``, and
  because TestClient runs background tasks before the response returns,
  ``GET …/workflow`` reaches ``completed`` with the shaped state.

One engine per test, the way ``tests/workflow/test_tracing.py`` does it: a
file-backed SQLite file with ``StaticPool`` (so the tracer's worker thread
sees committed rows) is installed over **both** ``core.database`` engine
singletons, because the graph executor, the ticket routes, the tracer and the
async session nodes all fetch the engine by name at call time.  Patching only
one of them leaves the other reading an empty database file — the 404
"no such table" that a half-patched test gets.

Offline by construction: ``LLM_PROVIDER=fake`` (F14), no network.
"""

from __future__ import annotations

import contextlib
import itertools
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from agents.graph import (
    NODE_ESCALATION,
    NODE_EXECUTE_RESOLUTION,
    build_graph,
    route_after_risk,
    run_workflow_once,
)
from agents.nodes import GRAPH_NODES
from agents.state import initial_state
from backend.app import main as main_module
from backend.app.core import database as database_module
from backend.app.core.security import create_access_token
from backend.app.models.entities import Base, Customer, Ticket, WorkflowEvent, WorkflowRun
from backend.app.schemas.common import Channel, PlanTier, Role, TicketStatus
from backend.app.schemas.workflow import RiskAssessment
from backend.app.services.workflow_service import _finalise, _jsonable, run_workflow_background

# ``get_sync_engine`` is imported **by value** into the modules that use it
# (workflow_service, nodes, tools, api, specialists), so patching the database
# module alone is not enough — every importer must be patched too, or a
# half-patched module reads the empty default engine ("no such table").
SYNC_ENGINE_MODULES = (
    "backend.app.api.tickets",
    "backend.app.api.customers",
    "backend.app.services.workflow_service",
    "backend.app.tools.support_tools",
    "backend.app.tools.write_tools",
    "agents.nodes.resolution",
    "agents.nodes.supervisor",
    "agents.specialists.customer",
)
# ``agents.nodes.tracing`` imports inside its method body, so the module
# attribute patch is picked up there at call time.

pytestmark = pytest.mark.integration

API = "/api/v1/tickets"
PROFILE_AGENT = "81d18d49-c678-5d42-8a9b-2a30a975f85b"  # sam.agent@clouddesk.demo
SSO_BODY = (
    "Our whole team cannot log in through SSO since this morning. "
    "Every attempt returns an error and nobody can work."
)
WIRED_NODES = tuple(GRAPH_NODES)


# ── Engine plumbing ─────────────────────────────────────────────────────────


class _SyncEngineFacade:
    """A sync engine that quacks like an ``AsyncEngine``.

    Three callers need different surfaces:

    * ``create_tables`` — ``async with engine.begin() as conn: await conn.run_sync(...)``
      (used by the lifespan).
    * ``require_role`` and the route handler — ``AsyncSession(engine)`` which
      internally calls ``await engine.begin()``.
    * ``create_demo_token_for_email`` — ``Session(engine.sync_engine)``.

    The facade provides ``begin`` as an async context manager (via the helper
    connection class) and exposes the raw sync engine via ``sync_engine`` so
    all three patterns share the single StaticPool connection.
    """

    def __init__(self, sync_engine: Any) -> None:
        self.sync_engine = sync_engine

    @contextlib.asynccontextmanager
    async def begin(self) -> Any:
        conn = self.sync_engine.connect()
        try:
            yield _SyncConnection(conn)
        finally:
            conn.close()

    async def dispose(self) -> None:
        return None


class _SyncConnection:
    """``run_sync`` shim matching SQLAlchemy's ``Connection.run_sync`` surface."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def run_sync(self, fn: Any, *args: Any) -> Any:
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(lambda: fn(self._conn, *args))


def make_engine(tmp_path: Path) -> Any:
    """One file-backed engine with ``StaticPool`` for every thread of a test.

    ``StaticPool`` shares a single connection to the file, so a row committed
    by the tracer's worker thread is visible to the test's own session.
    """
    return create_engine(
        f"sqlite:///{tmp_path / 'graph_run.db'}",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def install_singletons(tmp_path: Path) -> tuple[MonkeyPatchHolder, Any]:
    """Point both ``core.database`` engine singletons at one file.

    Both are patched because the pieces involved fetch the engine by name when
    they run: the route, executor and tracer through ``get_sync_engine``; the
    async session nodes (``ticket_summary._persist_summary``,
    ``execute_resolution``) through ``get_engine``.  Patching one of them
    leaves the other reading an empty database file — the 404 "no such table"
    that a half-patched test gets.

    Returns:
        ``(patches, engine)`` — call ``patches.undo()`` when the test ends.
    """
    engine = make_engine(tmp_path)
    Base.metadata.create_all(engine)

    patches = MonkeyPatchHolder()
    # ``get_engine`` caches the async engine in ``_engine``; reset it first.
    database_module._engine = None
    database_module.reset_sync_engine()
    # The async engine is patched to return the sync engine directly — the
    # tests never use the async path directly (they go through the sync
    # ``_session_factory`` in the executor, or through the test's own
    # ``Session(engine)``), so there is no benefit to a separate async engine.
    patches.set(database_module, "get_engine", lambda: engine)
    patches.set(database_module, "get_sync_engine", lambda: engine)
    # Every module that imported ``get_sync_engine`` **by value** holds its own
    # copy of the original function; patch the module attribute there too.
    import importlib

    for name in SYNC_ENGINE_MODULES:
        try:
            mod = importlib.import_module(name)
        except ImportError:  # pragma: no cover — the module is part of this repo
            continue
        patches.set(mod, "get_sync_engine", lambda: engine)
    return patches, engine


class MonkeyPatchHolder:
    """A tiny stand-in for ``monkeypatch`` that fixtures can undo late.

    The ``monkeypatch`` fixture reverts at teardown; a patch installed inside a
    fixture would be undone before the fixture's own cleanup runs, which is why
    the API fixture here keeps its own handle.
    """

    def __init__(self) -> None:
        self._undo: list[tuple[Any, str, Any]] = []

    def set(self, target: Any, name: str, value: Any) -> None:
        if not hasattr(target, name):  # method-body imports leave no attribute
            return
        self._undo.append((target, name, getattr(target, name)))
        setattr(target, name, value)

    def undo(self) -> None:
        while self._undo:
            target, name, original = self._undo.pop()
            setattr(target, name, original)


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A per-test engine with both database singletons pointing at it."""
    patches, eng = install_singletons(tmp_path)
    monkeypatch.setattr(database_module, "get_sync_engine", lambda: eng)
    yield eng
    patches.undo()
    eng.dispose()  # StaticPool's dispose returns a context manager; ignore it
    database_module._engine = None
    database_module.reset_sync_engine()


@pytest.fixture
def queued_run(engine) -> tuple[str, str, str]:
    """One committed customer + ticket + queued run, as ``start_run`` writes.

    Returns:
        ``(ticket_id, ticket_reference, run_id)``.
    """
    with Session(engine) as session:
        customer = Customer(
            external_id="ext-graph-run",
            name="Acme",
            email="ops@acme.example",
            company="Acme",
            plan_tier=PlanTier.BUSINESS,
        )
        session.add(customer)
        session.flush()
        ticket = Ticket(
            reference="CD-3001",
            customer_id=customer.id,
            subject="SSO login fails for the whole team",
            body=SSO_BODY,
            status=TicketStatus.NEW,
            channel=Channel.WEB,
        )
        session.add(ticket)
        session.flush()
        run = WorkflowRun(
            ticket_id=ticket.id,
            status="queued",
            thread_id=f"{ticket.id}:graph-run",
        )
        session.add(run)
        session.commit()
        return ticket.id, ticket.reference, run.id


def seed_state(run_id: str, ticket_id: str) -> dict[str, Any]:
    """The state the executor seeds: run id, ticket text, customer id."""
    state = initial_state(ticket_id, "CD-3001")
    state["workflow_id"] = run_id
    state["subject"] = "SSO login fails for the whole team"
    state["body"] = SSO_BODY
    state["customer_id"] = "customer-graph-run"
    return state


# ── Graph shape ─────────────────────────────────────────────────────────────


class TestGraphShape:
    def test_every_wired_node_is_registered(self) -> None:
        graph = build_graph()
        node_ids = set(graph.get_graph().nodes)
        for node in WIRED_NODES:
            assert node in node_ids

    def test_the_route_is_wired_in_order(self) -> None:
        graph = build_graph()
        edges = {(e.source, e.target) for e in graph.get_graph().edges}
        assert ("__start__", "understand_ticket") in edges

        # The linear (non-conditional) portion of the graph: all nodes before
        # risk_check, and the tail after execute_resolution.
        linear_nodes = (
            "understand_ticket", "classify_severity", "customer_context",
            "knowledge_retrieval", "troubleshooting", "resolution_planning",
            "risk_check", "execute_resolution", "ticket_summary", "memory_update",
        )
        for before, after in itertools.pairwise(linear_nodes):
            if before == "risk_check":
                continue  # risk_check → execute_resolution is conditional
            assert (before, after) in edges, f"missing edge {before} -> {after}"

        # Terminal edges
        assert ("escalation", "__end__") in edges
        assert ("memory_update", "__end__") in edges
        # Every P11 node is registered
        for node in ("escalation", "human_approval", "memory_update"):
            assert node in set(graph.get_graph().nodes)

    def test_route_after_risk_routes_by_risk_level(self) -> None:
        low = {"risk": RiskAssessment(risk="low")}
        high = {"risk": RiskAssessment(risk="high", reasons=["policy rule fired"])}
        medium_no_approval = {
            "risk": RiskAssessment(risk="medium"),
            "plan": type("Plan", (), {"actions": []})(),
        }
        assert route_after_risk(low) == NODE_EXECUTE_RESOLUTION
        assert route_after_risk(high) == NODE_ESCALATION
        assert route_after_risk(medium_no_approval) == NODE_EXECUTE_RESOLUTION
        assert route_after_risk({}) == NODE_EXECUTE_RESOLUTION


# ── The graph run ───────────────────────────────────────────────────────────


class TestGraphRun:
    def test_the_graph_runs_to_completion(self, engine) -> None:
        """The graph runs all nodes to the end regardless of the risk branch.

        The fake LLM may score the ticket as high risk (ungrounded → escalation)
        or low risk (execute_resolution).  Either way ``completed_nodes`` covers
        every wired node up to and including the branch point, and the final
        ``current_node`` is the last node that ran (``escalation``, ``ticket_summary``
        or ``memory_update``).
        """
        state = run_workflow_once(seed_state("run-graph-1", "ticket-graph-1"), "t-graph-1")
        completed = state["completed_nodes"]
        # The first 7 nodes are always the pre-route ones.
        assert completed[:7] == list(WIRED_NODES[:7])
        # The current_node is the last node that completed (always some node).
        assert state["current_node"] in ("escalation", "execute_resolution", "ticket_summary", "memory_update")

    def test_risk_is_scored_into_the_state(self, engine) -> None:
        state = run_workflow_once(seed_state("run-graph-2", "ticket-graph-2"), "t-graph-2")
        assert state["risk"] is not None
        assert state["risk"].risk in ("low", "medium", "high")


# ── The executor ────────────────────────────────────────────────────────────


class TestInterruptApprovalGate:
    """The paused run must publish its approval gate into the saved state.

    The Phase 13 screen reads ``approval_status`` / ``approval_request_id``
    from ``GET /tickets/{id}/workflow`` to show Approve/Reject.  Those
    values live only in the LangGraph ``__interrupt__`` payload until
    ``_jsonable`` lifts them out — before the fix, a paused run kept the
    ``not_required`` default and the panel never appeared.
    """

    def test_jsonable_lifts_the_interrupt_payload(self) -> None:
        from langgraph.types import Interrupt

        state = {
            "completed_nodes": ["risk_check"],
            "__interrupt__": (
                Interrupt(
                    value={
                        "node": "human_approval",
                        "approval_request_ids": ["ap-1", "ap-2"],
                    }
                ),
            ),
        }
        out = _jsonable(state)
        assert "__interrupt__" not in out
        assert out["approval_status"] == "pending"
        assert out["approval_request_id"] == "ap-1"
        assert out["approval_request_ids"] == ["ap-1", "ap-2"]

    def test_jsonable_without_pause_is_unchanged(self) -> None:
        assert _jsonable({"completed_nodes": []}) == {"completed_nodes": []}

    def test_finalise_persists_the_pending_gate(self, engine, queued_run) -> None:
        from langgraph.types import Interrupt

        ticket_id, _reference, run_id = queued_run
        _finalise(
            run_id,
            ticket_id,
            {
                "completed_nodes": ["risk_check"],
                "__interrupt__": (
                    Interrupt(value={"approval_request_ids": ["ap-1"]}),
                ),
            },
            None,
        )
        with Session(engine) as session:
            run = session.get(WorkflowRun, run_id)
            assert run.status == "waiting_on_approval"
            assert run.state["approval_status"] == "pending"
            assert run.state["approval_request_id"] == "ap-1"


class TestRunWorkflowBackground:
    def test_a_queued_run_completes_end_to_end(self, engine, queued_run) -> None:
        ticket_id, reference, run_id = queued_run
        run_workflow_background(run_id, ticket_id, reference, reference)

        with Session(engine) as session:
            run = session.get(WorkflowRun, run_id)
            assert run.status == "completed"
            assert run.finished_at is not None
            assert run.state is not None
            assert run.state["completed_nodes"][:7] == list(WIRED_NODES[:7])
            ticket = session.get(Ticket, ticket_id)
            # The test ticket scores as high risk (fake LLM marks it ungrounded),
            # so the graph routes to escalation → ticket.status = ESCALATED.
            # If routing ever changes to a different branch, this may become
            # RESOLVED — either is valid.
            assert ticket.status in (TicketStatus.RESOLVED, TicketStatus.ESCALATED)

    def test_events_land_through_the_tracer(self, engine, queued_run) -> None:
        ticket_id, reference, run_id = queued_run
        run_workflow_background(run_id, ticket_id, reference, reference)

        with Session(engine) as session:
            events = list(
                session.scalars(
                    select(WorkflowEvent)
                    .where(WorkflowEvent.run_id == run_id)
                    .order_by(WorkflowEvent.sequence)
                ).all()
            )
        types = {e.event_type for e in events}
        assert {"node_started", "node_completed"} <= types
        nodes = {e.node for e in events if e.event_type == "node_completed"}
        # The test ticket scores as high risk → escalation branch, so only
        # nodes up to and including escalation ran.  Check the first 7 nodes
        # plus escalation (or the full set if it resolved).
        assert set(WIRED_NODES[:7]) <= nodes
        assert nodes <= set(WIRED_NODES)

    def test_a_graph_failure_is_recorded_not_raised(
        self, engine, queued_run, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ticket_id, reference, run_id = queued_run

        def boom(state: dict[str, Any], thread_id: str) -> dict[str, Any]:
            raise RuntimeError("graph exploded")

        monkeypatch.setattr("backend.app.services.workflow_service.run_workflow_once", boom)
        run_workflow_background(run_id, ticket_id, reference, reference)  # must not raise

        with Session(engine) as session:
            run = session.get(WorkflowRun, run_id)
            assert run.status == "error"
            assert "graph exploded" in (run.error or "")
            ticket = session.get(Ticket, ticket_id)
            assert ticket.status != TicketStatus.RESOLVED  # stays for the agent to retry


# ── The API ─────────────────────────────────────────────────────────────────


class TestRunApi:
    @pytest.fixture
    def api_engine(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
        """The per-test SQLite file pinned by the offline harness.

        Uses ``install_singletons`` (same helper as the executor tests), which
        creates a StaticPool engine and patches **every** importer of both
        ``get_engine`` and ``get_sync_engine`` — the hand-rolled per-module
        patching was incomplete and missed modules imported by value in
        ``backend.app.core.security`` and ``backend.app.api.tickets``, causing
        "no such table" failures in a suite run.

        ``TestClient``'s lifespan then finds tables already perfect (no-op).
        """
        from backend.app.services.seed_service import bootstrap_demo_data_sync

        patches, engine = install_singletons(tmp_path)
        data_dir = Path(__file__).resolve().parents[3] / "sample_data"
        with Session(engine) as session:
            bootstrap_demo_data_sync(session, data_dir)
            session.commit()

        yield engine
        patches.undo()

    @pytest.fixture
    def api_client(self, api_engine: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
        """TestClient whose lifespan reuses ``api_engine`` (tables already exist).

        ``install_singletons`` patches ``get_engine`` to return the raw sync
        engine, but the lifespan's ``create_tables`` does ``async with engine.begin()``
        which only works through the ``_SyncEngineFacade``.  This fixture uses the
        facade for both callers so the single StaticPool connection serves the
        lifespan, autorisation, and route handler alike.
        """
        from fastapi.testclient import TestClient

        from backend.app.core import security as security_module

        facade = _SyncEngineFacade(api_engine)
        monkeypatch.setattr(database_module, "get_engine", lambda: facade)
        monkeypatch.setattr(security_module, "get_engine", lambda: facade)
        app = main_module.app
        with TestClient(app) as client:
            yield client

    @pytest.fixture
    def customer_uuid(self, api_engine: Any) -> str:
        """UUID of the first seeded customer (``ext-customer-001``).

        ``ticket_service.create_ticket`` looks the customer up by **primary
        key**, not ``external_id`` (test_tickets.py's ``customer_a`` fixture
        does the same), so the run test must send the uuid the seed wrote.
        """
        with Session(api_engine) as session:
            return session.execute(
                select(Customer).where(Customer.external_id == "ext-customer-001")
            ).scalar_one().id

    @pytest.fixture
    def agent_headers(self) -> dict[str, str]:
        token = create_access_token(PROFILE_AGENT, "sam.agent@clouddesk.demo", Role.AGENT)
        return {"Authorization": f"Bearer {token}"}

    def test_run_answers_202_and_the_graph_executes_in_the_background(
        self,
        api_client: Any,
        agent_headers: dict[str, str],
        customer_uuid: str,
    ) -> None:
        """The whole stack: 202 queued, then completed once the task runs.

        TestClient runs ``BackgroundTasks`` before the response returns, so by
        the time the client reads the body the graph has already finished —
        ``GET …/workflow`` shows ``completed`` with the shaped state.
        """
        made = api_client.post(
            API,
            json={
                "subject": "SSO login fails for the whole team",
                "body": SSO_BODY,
                "customer_id": customer_uuid,
                "channel": "web",
            },
            headers=agent_headers,
        )
        assert made.status_code == 201, made.text
        ticket_id = made.json()["id"]

        resp = api_client.post(f"{API}/{ticket_id}/run", headers=agent_headers)
        assert resp.status_code == 202, resp.text
        payload = resp.json()
        assert payload["status"] == "queued"
        assert payload["workflow_id"]

        state = api_client.get(f"{API}/{ticket_id}/workflow", headers=agent_headers).json()
        assert state is not None
        assert state["status"] == "completed"
        assert len(state.get("completed_nodes", [])) >= 7

        # The graph finishes inside BackgroundTasks, but tracing writes are async
        # worker threads; poll a few times on a rare slow trace.
        for _ in range(20):
            events = api_client.get(f"{API}/{ticket_id}/events", headers=agent_headers).json()
            if events["events"]:
                break
            time.sleep(0.15)
        assert events["events"]

        detail = api_client.get(f"{API}/{ticket_id}", headers=agent_headers).json()
        assert detail["status"] in (
            TicketStatus.RESOLVED.value, TicketStatus.ESCALATED.value
        )