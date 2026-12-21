"""P8-3 — the memory service: the workflow's single entry point.

Tests run against a per-test SQLite file (long-term) and fakeredis
(short-term), so nothing touches the network and no state leaks between tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session as SyncSession

from backend.app.core.redis import reset_redis
from backend.app.models.entities import Base, Customer, CustomerMemory
from backend.app.services.seed_service import bootstrap_demo_data_sync
from memory.memory_service import (
    MemoryServiceError,
    recall_customer,
    record_resolution,
)
from memory.short_term import (
    CONVERSATION_PREFIX,
    WORKFLOW_PREFIX,
    ShortTermMemory,
)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Any]:
    import backend.app.core.database as database_module

    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()

    test_engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}", future=True)
    Base.metadata.create_all(test_engine)
    data_dir = Path(__file__).resolve().parents[3] / "sample_data"
    with SyncSession(test_engine) as session:
        bootstrap_demo_data_sync(session, data_dir)
        session.commit()

    yield test_engine

    test_engine.dispose()
    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()


@pytest.fixture
def session(engine: Any) -> Iterator[SyncSession]:
    with SyncSession(engine) as s:
        yield s
        s.rollback()


@pytest.fixture
def stm() -> ShortTermMemory:
    """A short-term facade on a fresh fakeredis instance."""
    return ShortTermMemory(fakeredis.FakeRedis(decode_responses=True))


@pytest.fixture
def customer_id(session: SyncSession) -> str:
    row = session.query(Customer).order_by(Customer.id).first()
    assert row is not None, "sample_data/customers.json is empty"
    return row.id


# ── recall_customer ─────────────────────────────────────────────────────────


class TestRecallCustomer:
    def test_shape_is_the_contract_shape(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        recalled = recall_customer(session, customer_id, ticket_id="CD-1001", short_term=stm)

        assert set(recalled) == {
            "customer_id",
            "notes",
            "conversation",
            "note_count",
            "available",
        }
        assert recalled["customer_id"] == customer_id
        assert recalled["notes"] == []
        assert recalled["conversation"] == []
        assert recalled["note_count"] == 0
        assert set(recalled["available"]) == {"long_term", "short_term"}

    def test_returns_prior_notes_and_the_conversation_together(
        self,
        session: SyncSession,
        customer_id: str,
        stm: ShortTermMemory,
    ) -> None:
        """F4: one call gives the agent both the durable history and this run."""
        record_resolution(
            session,
            customer_id,
            ticket_id="CD-1001",
            past_issue="SSO login fails for the whole team",
            resolution_note="Reset the IdP metadata",
            short_term=stm,
        )

        stm.append_message("CD-1001", "customer", "Still cannot log in")

        recalled = recall_customer(
            session, customer_id, ticket_id="CD-1001", short_term=stm
        )

        assert recalled["note_count"] >= 2
        assert any("SSO login fails" in note["content"] for note in recalled["notes"])
        assert recalled["conversation"] == [
            {"role": "customer", "content": "Still cannot log in"}
        ]

    def test_returns_at_most_ten_notes(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        for index in range(15):
            record_resolution(
                session,
                customer_id,
                past_issue=f"Distinct issue number {index}",
                short_term=stm,
            )

        recalled = recall_customer(session, customer_id, short_term=stm)
        assert recalled["note_count"] <= 10
        assert len(recalled["notes"]) <= 10

    def test_no_ticket_id_means_no_conversation(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        stm.append_message("CD-1001", "customer", "Hello")
        recalled = recall_customer(session, customer_id, short_term=stm)
        assert recalled["conversation"] == []

    def test_missing_customer_id_raises(
        self, session: SyncSession, stm: ShortTermMemory
    ) -> None:
        with pytest.raises(MemoryServiceError):
            recall_customer(session, "", short_term=stm)
        with pytest.raises(MemoryServiceError):
            record_resolution(session, "", short_term=stm)

    def test_a_database_failure_degrades_to_no_notes(
        self, customer_id: str, stm: ShortTermMemory
    ) -> None:
        class _BrokenSession:
            def add(self, obj: Any) -> None:
                raise RuntimeError("database is down")

            def flush(self) -> None:
                raise RuntimeError("database is down")

            def commit(self) -> None:
                raise RuntimeError("database is down")

            def rollback(self) -> None:
                pass

        recalled = recall_customer(_BrokenSession(), customer_id, short_term=stm)
        assert recalled["notes"] == []
        assert recalled["note_count"] == 0


# ── record_resolution ───────────────────────────────────────────────────────


class TestRecordResolution:
    def test_a_completed_run_writes_and_reports(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        outcome = record_resolution(
            session,
            customer_id,
            ticket_id="CD-1002",
            past_issue="Charged for 8 seats, uses 5",
            troubleshooting_steps=["Checked the seat count", "Checked the invoice"],
            resolution_note="Issued a partial refund request",
            short_term=stm,
        )

        assert outcome["stored"] == 3
        assert outcome["skipped"] == 0
        assert outcome["customer_id"] == customer_id
        assert outcome["ticket_id"] == "CD-1002"
        assert session.query(CustomerMemory).count() == 3

    def test_the_notes_are_committed_so_a_later_read_sees_them(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        record_resolution(
            session,
            customer_id,
            past_issue="Locked out after MFA attempts",
            short_term=stm,
        )

        # A brand-new session must see the committed row.
        with SyncSession(session.get_bind()) as fresh:
            assert fresh.query(CustomerMemory).count() == 1

    def test_running_the_same_ticket_twice_does_not_duplicate(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        """The demo checkpoint: CD-1002 through approval twice, no duplicate note."""
        first = record_resolution(
            session,
            customer_id,
            ticket_id="CD-1002",
            past_issue="Charged for 8 seats, uses 5",
            resolution_note="Issued a partial refund request",
            short_term=stm,
        )
        second = record_resolution(
            session,
            customer_id,
            ticket_id="CD-1002",
            past_issue="Charged for 8 seats, uses 5",
            resolution_note="Issued a partial refund request",
            short_term=stm,
        )

        assert first["stored"] == 2
        assert second["stored"] == 0
        assert second["skipped"] == 2
        assert session.query(CustomerMemory).count() == 2

    def test_secrets_never_reach_the_table(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        record_resolution(
            session,
            customer_id,
            past_issue="Card 4111111111111111 on file, password=hunter2cannotbeused",
            resolution_note="Rotate tok_syntheticTESTONLY00000000",
            short_term=stm,
        )

        stored = " ".join(row.content for row in session.query(CustomerMemory).all())
        assert "4111111111111111" not in stored
        assert "hunter2cannotbeused" not in stored
        assert "tok_syntheticTESTONLY00000000" not in stored
        assert "[REDACTED]" in stored

    def test_short_term_state_is_cleared_after_a_run(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        stm.append_message("CD-1003", "customer", "The sync keeps failing")
        stm.save_workflow_state("CD-1003", {"node": "resolution_planning"})

        outcome = record_resolution(
            session,
            customer_id,
            ticket_id="CD-1003",
            past_issue="API 429 on the nightly sync",
            resolution_note="Raised the rate limit",
            short_term=stm,
        )

        assert outcome["cleared_short_term"] is True
        assert stm.get_conversation("CD-1003") == []
        assert stm.get_workflow_state("CD-1003") is None

    def test_clear_short_term_can_be_switched_off(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        stm.append_message("CD-1004", "customer", "Uploads fail")
        record_resolution(
            session,
            customer_id,
            ticket_id="CD-1004",
            past_issue="Storage quota exceeded",
            clear_short_term=False,
            short_term=stm,
        )

        assert stm.get_conversation("CD-1004") != []

    def test_one_customers_run_never_writes_another_customers_notes(
        self, session: SyncSession, stm: ShortTermMemory
    ) -> None:
        customers = session.query(Customer).order_by(Customer.id).all()
        assert len(customers) >= 2, "need two customers for this test"
        first = customers[0].id

        record_resolution(
            session,
            first,
            past_issue="Only the first customer's problem",
            short_term=stm,
        )

        for row in session.query(CustomerMemory).all():
            assert row.customer_id == first

    def test_no_ticket_id_still_records_and_leaves_short_term_alone(
        self, session: SyncSession, customer_id: str, stm: ShortTermMemory
    ) -> None:
        stm.append_message("CD-1005", "customer", "Something else")
        outcome = record_resolution(
            session,
            customer_id,
            past_issue="Suspicious logins",
            short_term=stm,
        )

        assert outcome["cleared_short_term"] is False
        assert stm.get_conversation("CD-1005") != []


# ── Layering ────────────────────────────────────────────────────────────────


class TestLayering:
    def test_the_service_imports_nothing_from_agents(self) -> None:
        """CLAUDE.md §4.2: the memory layer never imports the agent layer.

        Only import statements are inspected — prose in a docstring that happens
        to mention "agents" is not an import.
        """
        import ast

        import memory.memory_service as module

        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")

        assert not any(name.split(".")[0] == "agents" for name in imported), imported

    def test_the_short_term_namespace_is_only_touched_through_the_facade(self) -> None:
        """The service must not build Redis keys itself."""
        import memory.memory_service as module

        source = Path(module.__file__).read_text(encoding="utf-8")
        assert f'"{CONVERSATION_PREFIX}"' not in source
        assert WORKFLOW_PREFIX not in source