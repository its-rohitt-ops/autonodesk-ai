"""The tracing seam and its real tracer — P10-6 tests (F13, N7).

Covers (CLAUDE.md §7.3, F13, N7; PLAN_PHASE Phase 9 exit criteria):

* :func:`tracer_for` returns a :class:`NullTracer` for a state without a
  ``workflow_id`` (node tests, graphs run outside the service) and a
  :class:`DbTracer` bound to the run when one is present;
* :class:`DbTracer` writes ``workflow_events`` rows — ``node_started`` /
  ``node_completed`` lifecycle, ``llm_called`` with usage counters on their own
  columns, ``tool_called`` with the payload — through ``get_sync_engine``;
* a node with a live tracer writes the same events end to end;
* every method swallows its own database errors (telemetry never fails a run);
* payloads carry no ticket text and no prompt bodies (N7), and the reason on a
  ``node_failed`` is truncated.

Offline by construction: ``LLM_PROVIDER=fake`` (F14), file-backed SQLite with
``StaticPool`` so the worker-thread writes see the committed rows.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from agents.nodes.supervisor import NODE_UNDERSTAND_TICKET, understand_ticket
from agents.nodes.tracing import (
    LLM_CALL,
    NODE_COMPLETED,
    NODE_STARTED,
    TOOL_CALL,
    DbTracer,
    NullTracer,
    resolve_run_id,
    tracer_for,
)
from agents.state import initial_state
from backend.app.core import database as database_module
from backend.app.models.entities import Base, Customer, Ticket, WorkflowEvent, WorkflowRun
from backend.app.schemas.common import Channel, PlanTier, TicketStatus

pytestmark = pytest.mark.integration

SSO_BODY = (
    "Our whole team cannot log in through SSO since this morning. "
    "Every attempt returns an error and nobody can work."
)
SECRET_PIECE = "AKIAQ7PLM2V9W4X8Z3R6"  # synthetic fixture: AKIA + 16 uppercase alphanumerics, hand-made, never a real credential


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def engine(tmp_path: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """A file-backed engine the tracer's worker-thread session can reach.

    ``StaticPool`` shares one connection to the file across threads, so a row
    committed by the worker thread is visible to the test's own session.

    ``database_module.get_sync_engine`` is monkeypatched so the worker thread
    (which calls the same function) uses the same engine — otherwise the
    fixture's ``engine`` local is invisible to the thread.
    """
    path = tmp_path / "tracing.db"
    eng = create_engine(
        f"sqlite:///{path}",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    database_module.reset_sync_engine()
    monkeypatch.setattr(database_module, "get_sync_engine", lambda: eng)
    return eng


@pytest.fixture
def run_id(engine) -> str:
    """One committed run (with its ticket row) the tracer can resolve.

    ``workflow_runs.ticket_id`` is a NOT NULL foreign key, so the run needs a
    real ticket to hang from — the same shape ``start_run`` writes.
    """
    with Session(engine) as session:
        customer = Customer(
            external_id="ext-trace-run",
            name="Acme",
            email="ops@acme.example",
            company="Acme",
            plan_tier=PlanTier.BUSINESS,
        )
        session.add(customer)
        session.flush()
        ticket = Ticket(
            reference="CD-2000",
            customer_id=customer.id,
            subject="SSO login fails",
            body=SSO_BODY,
            status=TicketStatus.NEW,
            channel=Channel.WEB,
        )
        session.add(ticket)
        session.flush()
        run = WorkflowRun(ticket_id=ticket.id, status="running",
                          thread_id=f"{ticket.id}:trace-run")
        session.add(run)
        session.commit()
        return run.id


def events_for(engine, run_id: str) -> list[WorkflowEvent]:
    """Every event row for a run, in sequence order."""
    with Session(engine) as session:
        rows = session.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.run_id == run_id)
            .order_by(WorkflowEvent.sequence)
        ).all()
        return list(rows)


# ── resolve_run_id / tracer_for ──────────────────────────────────────────────


class TestTracerSelection:
    def test_a_state_without_a_run_id_gets_a_no_op_tracer(self) -> None:
        state = initial_state("t-1", "CD-2001")
        assert resolve_run_id(state) == ""
        assert isinstance(tracer_for(state), NullTracer)

    def test_a_non_string_workflow_id_is_ignored(self) -> None:
        state = initial_state("t-1", "CD-2001")
        state["workflow_id"] = 17  # type: ignore[assignment]
        assert isinstance(tracer_for(state), NullTracer)

    def test_a_state_with_a_run_id_gets_a_db_tracer(self) -> None:
        state = initial_state("t-1", "CD-2001")
        state["workflow_id"] = " run-9 "  # type: ignore[dict-item]
        tracer = tracer_for(state)
        assert isinstance(tracer, DbTracer)
        assert tracer.run_id == "run-9"  # stripped


# ── DbTracer writes ──────────────────────────────────────────────────────────


class TestDbTracerWrites:
    @pytest.mark.asyncio
    async def test_lifecycle_writes_started_and_completed(self, engine, run_id) -> None:
        tracer = DbTracer(run_id)
        await tracer.started("understand_ticket")
        await tracer.completed("understand_ticket")

        rows = events_for(engine, run_id)
        assert [(r.node, r.event_type) for r in rows] == [
            ("understand_ticket", NODE_STARTED),
            ("understand_ticket", NODE_COMPLETED),
        ]
        assert [r.sequence for r in rows] == [0, 1]

    @pytest.mark.asyncio
    async def test_llm_counters_land_on_their_own_columns(self, engine, run_id) -> None:
        tracer = DbTracer(run_id)
        usage = {
            "prompt_tokens": 120,
            "completion_tokens": 30,
            "total_tokens": 150,
            "estimated_cost_usd": 0.0012,
        }
        await tracer.record_llm("classify_severity", "severity", usage, 42.5)

        (row,) = events_for(engine, run_id)
        assert row.event_type == LLM_CALL
        assert row.tokens_in == 120
        assert row.tokens_out == 30
        assert row.cost_usd == pytest.approx(0.0012)
        assert row.duration_ms == pytest.approx(42.5)
        assert row.payload == {"label": "severity", **usage}

    @pytest.mark.asyncio
    async def test_missing_counters_stay_none_not_zero(self, engine, run_id) -> None:
        tracer = DbTracer(run_id)
        await tracer.record_llm("ticket_summary", "summary", {}, None)

        (row,) = events_for(engine, run_id)
        assert row.tokens_in is None
        assert row.tokens_out is None
        assert row.cost_usd is None
        assert row.duration_ms is None

    @pytest.mark.asyncio
    async def test_tool_payload_is_recorded(self, engine, run_id) -> None:
        tracer = DbTracer(run_id)
        await tracer.record_tool_call(
            "execute_resolution", tool="create_refund_request", ok=False, error="approval"
        )

        (row,) = events_for(engine, run_id)
        assert row.event_type == TOOL_CALL
        assert row.payload["tool"] == "create_refund_request"
        assert row.payload["ok"] is False

    @pytest.mark.asyncio
    async def test_failed_reason_is_truncated(self, engine, run_id) -> None:
        tracer = DbTracer(run_id)
        await tracer.failed("risk_check", "x" * 500)

        (row,) = events_for(engine, run_id)
        assert row.event_type == "node_failed"
        assert len(row.payload["message"]) == 200

    @pytest.mark.asyncio
    async def test_no_prompt_or_ticket_text_in_any_payload(
        self, engine, run_id
    ) -> None:
        # N7: the payload is labels and counters only.
        tracer = DbTracer(run_id)
        await tracer.started("understand_ticket")
        await tracer.record_llm(
            "understand_ticket",
            "classification",
            {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6,
             "estimated_cost_usd": 0.0},
            1.0,
        )
        await tracer.completed("understand_ticket")
        blob = repr([events_for(engine, run_id)])
        assert SSO_BODY not in blob
        assert SECRET_PIECE not in blob


# ── The seam's safety rules ──────────────────────────────────────────────────


class TestSeamSafety:
    @pytest.mark.asyncio
    async def test_an_unknown_run_writes_nothing(self, engine, run_id) -> None:
        # A state whose run row was never committed (or belongs to another
        # database): at most one failed lookup, no rows, no exception.
        tracer = DbTracer("no-such-run")
        await tracer.started("understand_ticket")
        await tracer.completed("understand_ticket")
        assert events_for(engine, run_id) == []

    @pytest.mark.asyncio
    async def test_a_database_failure_never_raises(self, monkeypatch) -> None:
        def boom() -> Any:
            raise RuntimeError("database down")

        monkeypatch.setattr(database_module, "get_sync_engine", boom)
        tracer = DbTracer("run-1")  # resolves against the patched engine
        # Every public method swallows its own error: telemetry never crashes.
        await tracer.started("n")
        await tracer.completed("n")
        await tracer.failed("n", "reason")
        await tracer.record_tool_call("n", tool="t")
        await tracer.record_llm("n", "label", {"prompt_tokens": 1}, 1.0)

    @pytest.mark.asyncio
    async def test_nodes_survive_a_tracer_that_raises(self) -> None:
        import agents.nodes.supervisor as supervisor_module

        class Broken(NullTracer):
            async def record_llm(self, *args: object, **kwargs: object) -> None:
                raise RuntimeError("telemetry down")

        state = initial_state("t-1", "CD-2001")
        state.update({"subject": "SSO login fails", "body": SSO_BODY})
        real = supervisor_module.tracer_for
        supervisor_module.tracer_for = lambda _state: Broken()  # type: ignore[assignment]
        try:
            update = await understand_ticket(state)
        finally:
            supervisor_module.tracer_for = real  # type: ignore[assignment]

        # A telemetry failure is a bad day, not a lost customer ticket.
        assert update["classification"] is not None
        assert update.get("errors", []) == []

    @pytest.mark.asyncio
    async def test_a_node_writes_its_lifecycle_events_end_to_end(
        self, engine, monkeypatch
    ) -> None:
        # One committed run + a patched engine => the real node call writes the
        # real events through the seam, with no node code changed.
        with Session(engine) as session:
            customer = Customer(
                external_id="ext-trace-1",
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
                subject="SSO login fails",
                body=SSO_BODY,
                status=TicketStatus.NEW,
                channel=Channel.WEB,
            )
            session.add(ticket)
            session.flush()
            run = WorkflowRun(ticket_id=ticket.id, status="running",
                              thread_id=f"{ticket.id}:trace")
            session.add(run)
            session.commit()
            run_id, ticket_id = run.id, ticket.id

        monkeypatch.setattr(database_module, "get_sync_engine", lambda: engine)

        state = initial_state(ticket_id, "CD-3001")
        state.update({"subject": "SSO login fails", "body": SSO_BODY})
        state["workflow_id"] = run_id

        update = await understand_ticket(state)
        assert update["classification"] is not None

        rows = events_for(engine, run_id)
        types = [r.event_type for r in rows]
        assert types == [NODE_STARTED, LLM_CALL, NODE_COMPLETED]
        assert rows[0].node == NODE_UNDERSTAND_TICKET
        # The state stays clean: telemetry lives in workflow_events, never here.
        assert all(
            key not in update
            for key in ("workflow_events", "event", "events", "trace", "traces")
        )