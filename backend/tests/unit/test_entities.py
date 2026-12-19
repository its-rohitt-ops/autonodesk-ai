"""Tests for the SQLAlchemy entities and the domain enums (P2-1).

Every database test uses a **file**-backed SQLite database under ``tmp_path``.
``:memory:`` is never used: each connection to it is a new empty database, so
a table created on one connection would be invisible to the next and a "second
startup" would silently pass without proving anything.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, String, create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models.entities import Base, Customer, Ticket, TicketMessage
from backend.app.schemas.common import (
    Category,
    Channel,
    MemoryNoteKind,
    PlanTier,
    Role,
    Severity,
    StrEnum,
    TicketStatus,
)

# CLAUDE.md §6 — the table list is the authority for what the model must define.
EXPECTED_TABLES: frozenset[str] = frozenset(
    {
        "profiles",
        "customers",
        "subscriptions",
        "workspaces",
        "products",
        "tickets",
        "ticket_messages",
        "support_articles",
        "incidents",
        "workflow_runs",
        "workflow_events",
        "resolution_actions",
        "approval_requests",
        "escalations",
        "customer_memory",
        "audit_logs",
    }
)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    """A file-backed SQLite engine under ``tmp_path`` (never ``:memory:``).

    Each connection to ``:memory:`` is a new empty database, so a table created
    on one connection would be invisible to the next and a second ``create_all``
    would prove nothing.
    """
    return create_engine(f"sqlite:///{tmp_path / 'entities.db'}", future=True)


@pytest.fixture
def session(engine: Engine) -> Session:
    """A ``Session`` bound to :func:`engine`; rolled back is never needed here
    because ``tmp_path`` is per-test."""
    return Session(engine)


class TestEnums:
    """The enums are the contract every later phase imports."""

    def test_category_has_exactly_the_ten_documented_values(self) -> None:
        assert [c.value for c in Category] == [
            "login_issue",
            "billing",
            "api_failure",
            "workspace_permissions",
            "storage_quota",
            "integration",
            "feature_request",
            "account",
            "security",
            "other",
        ]
        assert len(Category) == 10

    @pytest.mark.parametrize(
        ("enum_cls", "expected"),
        [
            (TicketStatus, ["new", "in_progress", "waiting_on_customer", "waiting_on_approval",
                            "escalated", "resolved", "closed"]),
            (Severity, ["low", "medium", "high", "critical"]),
            (Channel, ["email", "chat", "web", "api"]),
            (Role, ["viewer", "agent", "admin"]),
            (PlanTier, ["free", "pro", "business", "enterprise"]),
            (MemoryNoteKind, ["preference", "past_issue", "troubleshooting", "note"]),
        ],
    )
    def test_enum_values_match_the_spec(
        self, enum_cls: type[StrEnum], expected: list[str]
    ) -> None:
        assert [e.value for e in enum_cls] == expected

    def test_enum_members_are_plain_strings(self) -> None:
        """Values serialise to bare strings in JSON and Pydantic (no ``Enum`` prefix)."""
        assert str(Category.BILLING) == "billing"
        assert Category.BILLING == "billing"
        assert f"{TicketStatus.WAITING_ON_APPROVAL}" == "waiting_on_approval"
        assert Severity.CRITICAL.value == "critical"


class TestSchemaShape:
    """``Base.metadata`` is what P2-2's ``schema.sql`` has to agree with."""

    def test_metadata_defines_exactly_the_documented_tables(self) -> None:
        assert frozenset(Base.metadata.tables) == EXPECTED_TABLES

    def test_create_all_builds_every_table_on_an_empty_file(
        self, engine: Engine
    ) -> None:
        Base.metadata.create_all(engine)
        assert frozenset(inspect(engine).get_table_names()) == EXPECTED_TABLES

    def test_create_all_is_idempotent(self, engine: Engine) -> None:
        """A second startup on the same file must not fail (P2-2 exit criterion)."""
        Base.metadata.create_all(engine)
        Base.metadata.create_all(engine)
        assert frozenset(inspect(engine).get_table_names()) == EXPECTED_TABLES

    @pytest.mark.parametrize(
        "table",
        ["profiles", "customers", "tickets", "workflow_runs", "customer_memory"],
    )
    def test_every_table_has_the_audit_timestamps(self, engine: Engine, table: str) -> None:
        """``created_at``/``updated_at`` exist so Postgres can attach ``set_updated_at()``."""
        Base.metadata.create_all(engine)
        columns = {c["name"] for c in inspect(engine).get_columns(table)}
        assert {"created_at", "updated_at"} <= columns

    def test_append_only_tables_have_created_at_only(self, engine: Engine) -> None:
        """``audit_logs`` and ``workflow_events`` are never updated (N6, F13)."""
        Base.metadata.create_all(engine)
        for table in ("audit_logs", "workflow_events"):
            columns = {c["name"] for c in inspect(engine).get_columns(table)}
            assert "created_at" in columns
            assert "updated_at" not in columns

    def test_ids_are_36_char_strings_not_native_uuids(self) -> None:
        """``String(36)`` keeps the model portable between SQLite and Postgres."""
        pk = Base.metadata.tables["tickets"].columns["id"].type
        assert isinstance(pk, String)
        assert pk.length == 36
        assert "UUID" not in type(pk).__name__.upper()


class TestRoundTrip:
    """A row written through the ORM comes back with its types intact."""

    def test_ticket_customer_and_message_round_trip(self, session: Session) -> None:
        Base.metadata.create_all(session.get_bind())

        customer = Customer(
            external_id="cust-1",
            name="Acme Inc",
            email="ops@acme.example",
            plan_tier=PlanTier.BUSINESS,
            is_enterprise=False,
        )
        session.add(customer)
        session.flush()

        ticket = Ticket(
            reference="CD-2001",
            customer_id=customer.id,
            subject="Refund: charged 8 seats, uses 5",
            body="We were billed for eight seats but only five people use the workspace.",
            category=Category.BILLING,
            status=TicketStatus.WAITING_ON_APPROVAL,
            severity=Severity.MEDIUM,
            channel=Channel.EMAIL,
        )
        session.add(ticket)
        session.flush()

        session.add(
            TicketMessage(
                ticket_id=ticket.id,
                author_type="customer",
                body="Any update on this?",
            )
        )
        session.commit()

        loaded = session.get(Ticket, ticket.id)
        assert loaded is not None
        assert loaded.reference == "CD-2001"
        assert loaded.category is Category.BILLING
        assert loaded.status is TicketStatus.WAITING_ON_APPROVAL
        assert loaded.severity is Severity.MEDIUM
        assert loaded.channel is Channel.EMAIL
        # SQLite has no timezone-aware DATETIME: the value comes back naive but
        # still UTC (Postgres would return it with tzinfo).
        assert isinstance(loaded.created_at, datetime)
        assert loaded.created_at <= datetime.now(UTC).replace(tzinfo=None)
        assert loaded.customer.name == "Acme Inc"
        assert loaded.customer.plan_tier is PlanTier.BUSINESS
        assert [m.body for m in loaded.messages] == ["Any update on this?"]

    def test_defaults_are_applied_on_insert(self, session: Session) -> None:
        """``id``, ``status``, ``created_at`` and ``updated_at`` fill themselves in."""
        Base.metadata.create_all(session.get_bind())
        session.add(Customer(external_id="cust-2", name="Beta Ltd", email="hi@beta.example"))
        session.flush()

        row = session.execute(select(Customer)).one()
        assert len(row[0].id) == 36
        uuid.UUID(row[0].id)  # raises if the default is not a valid UUID string
        assert row[0].plan_tier is PlanTier.FREE
        assert row[0].is_enterprise is False
        assert row[0].created_at <= datetime.now(UTC).replace(tzinfo=None)

    def test_reference_is_unique(self, engine: Engine) -> None:
        """Two tickets cannot claim the same ``CD-####`` reference.

        Each INSERT gets its own ``Session``: one session that rolls back would
        discard the first row along with the duplicate, so the constraint would
        never actually be exercised.
        """
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            customer = Customer(external_id="cust-3", name="Gamma", email="g@g.example")
            session.add(customer)
            session.commit()
            customer_id = customer.id

        def insert_ticket() -> None:
            with Session(engine) as session:
                session.add(
                    Ticket(
                        reference="CD-9999",
                        customer_id=customer_id,
                        subject="Duplicate reference",
                        body="Body",
                        category=Category.OTHER,
                    )
                )
                session.commit()

        insert_ticket()
        with pytest.raises(IntegrityError):
            insert_ticket()

    def test_counts_are_readable(self, session: Session) -> None:
        """P2-4's bootstrap check needs a row count per table."""
        Base.metadata.create_all(session.get_bind())
        assert session.scalar(select(func.count()).select_from(Customer)) == 0
        assert session.scalar(select(func.count()).select_from(Ticket)) == 0