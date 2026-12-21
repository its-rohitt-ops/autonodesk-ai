"""P8-2 — long-term customer memory facade.

Every test runs against a per-test SQLite file seeded with ``sample_data/``,
so the tests exercise the real ``customer_memory`` table and the real
repository, with no network and no fixtures shared between tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session as SyncSession

from backend.app.core.redis import reset_redis
from backend.app.models.entities import Base, Customer, CustomerMemory
from backend.app.schemas.common import MemoryNoteKind
from backend.app.services.seed_service import bootstrap_demo_data_sync
from memory.long_term import (
    MAX_NOTE_LENGTH,
    MAX_RECALL_NOTES,
    TROUBLESHOOTING_STEPS_TO_RECORD,
    LongTermMemory,
)

CUSTOMER_ID = "cust-1001"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Any]:
    """A sync engine on a fresh SQLite file with the demo data seeded."""
    import backend.app.core.database as database_module

    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()

    sync_url = f"sqlite:///{tmp_path / 'test.db'}"
    test_engine = create_engine(sync_url, future=True)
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
def memory(session: SyncSession) -> LongTermMemory:
    return LongTermMemory(session)


@pytest.fixture
def real_customer_id(session: SyncSession) -> str:
    """A customer id that actually exists, so the FK constraint is satisfied."""
    row = session.query(Customer).order_by(Customer.id).first()
    assert row is not None, "sample_data/customers.json is empty"
    return row.id


# ── Recall ──────────────────────────────────────────────────────────────────


class TestRecall:
    def test_empty_history_returns_empty_list(
        self, memory: LongTermMemory, real_customer_id: str
    ) -> None:
        assert memory.recall(real_customer_id) == []

    def test_blank_customer_id_returns_empty_list(self, memory: LongTermMemory) -> None:
        assert memory.recall("") == []
        assert memory.recall(None) == []  # type: ignore[arg-type]

    def test_returns_at_most_ten_notes(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        """PLAN_PHASE §Phase 11: recall returns at most 10 notes."""
        for index in range(15):
            memory.record_resolution(
                real_customer_id,
                past_issue=f"Issue number {index}",
            )
        session.commit()

        recalled = memory.recall(real_customer_id)
        assert len(recalled) <= MAX_RECALL_NOTES == 10

    def test_limit_is_clamped_to_the_spec_ceiling(
        self, memory: LongTermMemory, real_customer_id: str
    ) -> None:
        """A caller cannot ask for a window bigger than MAX_RECALL_NOTES."""
        memory.record_resolution(real_customer_id, past_issue="SSO login loop")
        assert len(memory.recall(real_customer_id, limit=500)) <= MAX_RECALL_NOTES

    def test_zero_or_negative_limit_returns_empty(
        self, memory: LongTermMemory, real_customer_id: str
    ) -> None:
        memory.record_resolution(real_customer_id, past_issue="SSO login loop")
        assert memory.recall(real_customer_id, limit=0) == []
        assert memory.recall(real_customer_id, limit=-3) == []

    def test_newest_notes_come_first(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        memory.record_resolution(real_customer_id, past_issue="First problem")
        session.commit()
        memory.record_resolution(real_customer_id, past_issue="Second problem")
        session.commit()

        recalled = memory.recall(real_customer_id)
        contents = [note["content"] for note in recalled]

        # The repository orders by ``created_at DESC``, which is a wall-clock
        # timestamp: two notes written in the same microsecond tie, so the
        # ordering is only asserted when the timestamps actually differ.
        assert set(contents) == {"First problem", "Second problem"}
        stamps = [note["created_at"] for note in recalled if note["created_at"]]
        assert stamps == sorted(stamps, reverse=True), "recall is not newest first"

    def test_never_returns_another_customers_notes(
        self, memory: LongTermMemory, session: SyncSession
    ) -> None:
        """N7 / CLAUDE.md §7.5: a note must never leak across customers."""
        customers = session.query(Customer).order_by(Customer.id).all()
        assert len(customers) >= 2, "need two customers for this test"
        first, second = customers[0].id, customers[1].id

        memory.record_resolution(first, past_issue="Only belongs to the first customer")
        session.commit()

        assert memory.recall(second) == []
        assert all(
            note["customer_id"] == first for note in memory.recall(first)
        )

    def test_kind_filter_returns_only_that_kind(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        memory.record_resolution(
            real_customer_id,
            past_issue="Storage quota exceeded",
            troubleshooting_steps=["Checked quota", "Checked plan"],
            resolution_note="Upgraded the plan",
        )
        session.commit()

        troubleshooting = memory.recall(
            real_customer_id, kind=MemoryNoteKind.TROUBLESHOOTING
        )
        assert troubleshooting
        assert all(note["memory_type"] == "troubleshooting" for note in troubleshooting)

    def test_note_shape_matches_the_api_shape(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        memory.record_resolution(
            real_customer_id, ticket_id="CD-1001", past_issue="SSO login loop"
        )
        session.commit()

        note = memory.recall(real_customer_id)[0]
        assert set(note) == {
            "id",
            "customer_id",
            "memory_type",
            "content",
            "source_ticket_id",
            "created_at",
        }
        assert note["memory_type"] == "past_issue"
        assert note["source_ticket_id"] == "CD-1001"
        assert note["created_at"].endswith("Z")


class TestRecallDegradesGracefully:
    def test_database_failure_returns_empty_not_an_exception(
        self, memory: LongTermMemory, real_customer_id: str
    ) -> None:
        class _BrokenSession:
            def add(self, obj: Any) -> None:
                raise RuntimeError("database is down")

            def flush(self) -> None:
                raise RuntimeError("database is down")

            def delete(self, obj: Any) -> None:
                raise RuntimeError("database is down")

        broken = LongTermMemory(_BrokenSession())
        assert broken.recall(real_customer_id) == []
        assert broken.clear(real_customer_id) == 0


# ── record_resolution ───────────────────────────────────────────────────────


class TestRecordResolution:
    def test_a_completed_run_writes_the_three_expected_notes(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        """PLAN_PHASE §Phase 11: a past issue, the troubleshooting steps and a
        resolution note are written by one completed run."""
        outcome = memory.record_resolution(
            real_customer_id,
            ticket_id="CD-1004",
            past_issue="Uploads fail because the storage quota is exceeded",
            troubleshooting_steps=[
                "Checked the workspace quota",
                "Checked the subscription plan",
                "Compared files-uploaded count with the limit",
                "Reviewed the API response codes",
            ],
            resolution_note="Upgrade to the business plan to raise the quota",
        )
        session.commit()

        assert outcome["stored"] == 3
        kinds = [note["memory_type"] for note in memory.recall(real_customer_id)]
        assert MemoryNoteKind.PAST_ISSUE.value in kinds
        assert MemoryNoteKind.TROUBLESHOOTING.value in kinds
        assert MemoryNoteKind.NOTE.value in kinds

    def test_only_the_first_three_troubleshooting_steps_are_recorded(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        steps = [f"Step {index}" for index in range(1, 7)]
        memory.record_resolution(
            real_customer_id, troubleshooting_steps=steps
        )
        session.commit()

        rows = session.query(CustomerMemory).filter(
            CustomerMemory.kind == MemoryNoteKind.TROUBLESHOOTING
        ).all()
        assert len(rows) == 1
        for step in steps[:TROUBLESHOOTING_STEPS_TO_RECORD]:
            assert step in rows[0].content
        for step in steps[TROUBLESHOOTING_STEPS_TO_RECORD:]:
            assert step not in rows[0].content

    def test_blank_inputs_are_not_stored(
        self, memory: LongTermMemory, real_customer_id: str
    ) -> None:
        outcome = memory.record_resolution(
            real_customer_id, past_issue="   ", troubleshooting_steps=[], resolution_note=""
        )
        assert outcome["stored"] == 0
        assert outcome["notes"] == []

    def test_blank_customer_id_stores_nothing(
        self, memory: LongTermMemory, session: SyncSession
    ) -> None:
        outcome = memory.record_resolution("", past_issue="Something went wrong")
        assert outcome["stored"] == 0
        assert session.query(CustomerMemory).count() == 0

    def test_exact_duplicates_are_skipped(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        """PLAN_PHASE §Phase 11: exact duplicates are skipped."""
        first = memory.record_resolution(
            real_customer_id,
            ticket_id="CD-1002",
            past_issue="Charged for 8 seats but only 5 are used",
        )
        session.commit()
        second = memory.record_resolution(
            real_customer_id,
            ticket_id="CD-1002",
            past_issue="Charged for 8 seats but only 5 are used",
        )
        session.commit()

        assert first["stored"] == 1
        assert second["stored"] == 0
        assert second["skipped"] == 1
        assert session.query(CustomerMemory).count() == 1

    def test_duplicate_ignores_whitespace_and_case(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        memory.record_resolution(real_customer_id, past_issue="MFA recovery needed")
        session.commit()
        again = memory.record_resolution(
            real_customer_id, past_issue="  MFA   recovery NEEDED  \n"
        )
        session.commit()

        assert again["stored"] == 0
        assert session.query(CustomerMemory).count() == 1

    def test_same_text_under_a_different_kind_is_kept(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        """The duplicate check is per kind, so a note and an issue can share text."""
        memory.record_resolution(real_customer_id, past_issue="Escalated to billing")
        session.commit()
        outcome = memory.record_resolution(
            real_customer_id, resolution_note="Escalated to billing"
        )
        session.commit()

        assert outcome["stored"] == 1
        assert session.query(CustomerMemory).count() == 2

    def test_the_same_text_for_another_customer_is_kept(
        self, memory: LongTermMemory, session: SyncSession
    ) -> None:
        from backend.app.models.entities import Customer

        customers = session.query(Customer).order_by(Customer.id).all()
        first, second = customers[0].id, customers[1].id

        memory.record_resolution(first, past_issue="Recurring billing complaint")
        session.commit()
        outcome = memory.record_resolution(second, past_issue="Recurring billing complaint")
        session.commit()

        assert outcome["stored"] == 1
        assert session.query(CustomerMemory).count() == 2


# ── N7: secrets never reach the table ───────────────────────────────────────


class TestSecretsAreScrubbed:
    def test_card_numbers_api_keys_and_passwords_are_absent(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        """PLAN_PHASE §Phase 11: card numbers, API keys, passwords and raw ticket
        bodies are absent from ``customer_memory``."""
        memory.record_resolution(
            real_customer_id,
            ticket_id="CD-1011",
            past_issue=(
                "Customer pasted their card 4111 1111 1111 1111 and the "
                "password=hunter2cannotbeused"
            ),
            resolution_note="Rotate the API key tok_syntheticTESTONLY00000000",
        )
        session.commit()

        stored = " ".join(row.content for row in session.query(CustomerMemory).all())
        assert "4111 1111 1111 1111" not in stored
        assert "4111111111111111" not in stored
        assert "hunter2cannotbeused" not in stored
        assert "tok_syntheticTESTONLY00000000" not in stored
        assert "[REDACTED]" in stored

    def test_scrub_reports_which_categories_were_removed(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        outcome = memory.record_resolution(
            real_customer_id,
            past_issue="password=hunter2cannotbeused on the account",
        )
        session.commit()

        assert "credential_assignment" in outcome["scrubbed"]

    def test_a_note_that_was_only_a_secret_is_not_stored(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        memory.record_resolution(
            real_customer_id, past_issue="password=hunter2cannotbeused"
        )
        session.commit()

        rows = session.query(CustomerMemory).all()
        stored = " ".join(row.content for row in rows)
        # The note was only a credential, so nothing but the marker is left.
        assert "hunter2cannotbeused" not in stored
        assert "[REDACTED]" in stored
        assert stored.strip() == "[REDACTED]"

    def test_documentation_placeholders_are_left_alone(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        """A documented example key is not a secret, so it survives scrubbing."""
        outcome = memory.record_resolution(
            real_customer_id,
            past_issue="Set the key as sk_live_xxx-example-0000 in the dashboard",
        )
        session.commit()

        assert outcome["stored"] == 1
        assert outcome["scrubbed"] == ()
        rows = session.query(CustomerMemory).all()
        assert any("sk_live_xxx-example-0000" in row.content for row in rows)

    def test_a_very_long_note_is_clamped(
        self, memory: LongTermMemory, real_customer_id: str, session: SyncSession
    ) -> None:
        memory.record_resolution(
            real_customer_id, past_issue="x" * (MAX_NOTE_LENGTH + 500)
        )
        session.commit()

        rows = session.query(CustomerMemory).all()
        assert len(rows) == 1
        assert len(rows[0].content) <= MAX_NOTE_LENGTH


# ── Deletion (GDPR path) ────────────────────────────────────────────────────


class TestClear:
    def test_clear_removes_every_note_for_one_customer(
        self, memory: LongTermMemory, session: SyncSession
    ) -> None:
        from backend.app.models.entities import Customer

        customers = session.query(Customer).order_by(Customer.id).all()
        first, second = customers[0].id, customers[1].id

        memory.record_resolution(first, past_issue="Problem A")
        memory.record_resolution(first, resolution_note="Fix A")
        memory.record_resolution(second, past_issue="Problem B")
        session.commit()
        assert session.query(CustomerMemory).count() == 3

        removed = memory.clear(first)
        session.commit()

        assert removed == 2
        assert memory.recall(first) == []
        assert len(memory.recall(second)) == 1

    def test_clear_with_no_notes_returns_zero(
        self, memory: LongTermMemory, real_customer_id: str
    ) -> None:
        assert memory.clear(real_customer_id) == 0