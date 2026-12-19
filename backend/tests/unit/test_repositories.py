"""Tests for the repository layer (P2-3).

Every test uses a **file-backed** SQLite database under ``tmp_path``, never
``:memory:`` (a new connection to ``:memory:`` is a new empty database, so
tables created on one connection would be invisible to the next).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from backend.app.models.entities import (
    Base,
    Customer,
    Profile,
    Ticket,
    WorkflowRun,
)
from backend.app.repositories import (
    ApprovalRequestRepository,
    AuditLogRepository,
    CustomerMemoryRepository,
    CustomerRepository,
    EscalationRepository,
    IncidentRepository,
    ProductRepository,
    ProfileRepository,
    ResolutionActionRepository,
    SubscriptionRepository,
    SupportArticleRepository,
    TicketMessageRepository,
    TicketRepository,
    WorkflowEventRepository,
    WorkflowRunRepository,
    WorkspaceRepository,
)
from backend.app.schemas.common import (
    Category,
    Channel,
    MemoryNoteKind,
    PlanTier,
    Role,
    Severity,
    TicketStatus,
)

# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    """File-backed SQLite engine under ``tmp_path`` (never ``:memory:``)."""
    return create_engine(f"sqlite:///{tmp_path / 'repos.db'}", future=True)


@pytest.fixture
def session(engine: Engine) -> Session:
    """Session against the file-backed engine; tmp_path is per-test."""
    Base.metadata.create_all(engine)
    session = Session(engine)
    yield session
    session.close()


@pytest.fixture
def customer(session: Session) -> Customer:
    repo = CustomerRepository(session)
    return repo.create(
        external_id="ext-cust-1",
        name="Acme Corp",
        email="ops@acme.example",
        company="Acme Inc",
        plan_tier=PlanTier.BUSINESS,
        is_enterprise=True,
    )


@pytest.fixture
def ticket(session: Session, customer: Customer) -> Ticket:
    repo = TicketRepository(session)
    return repo.create(
        reference="CD-TEST-001",
        customer_id=customer.id,
        subject="Test ticket subject",
        body="Test ticket body content.",
        category=Category.BILLING,
        status=TicketStatus.NEW,
        severity=Severity.LOW,
        channel=Channel.WEB,
    )


@pytest.fixture
def profile(session: Session) -> Profile:
    repo = ProfileRepository(session)
    return repo.create(
        email="admin@clouddesk.demo",
        full_name="Admin User",
        role=Role.ADMIN,
    )


@pytest.fixture
def workflow_run(session: Session, ticket: Ticket) -> WorkflowRun:
    repo = WorkflowRunRepository(session)
    return repo.create(
        ticket_id=ticket.id,
        status="queued",
        thread_id="thread-abc-123",
        state={"phase": "understand"},
    )


# ── BaseRepository ───────────────────────────────────────────────────────────


class TestBaseRepository:
    """Generic CRUD covered by every concrete repository."""

    def test_create_assigns_id(self, session: Session) -> None:
        repo = CustomerRepository(session)
        c = repo.create(external_id="new-cust", name="NewCo", email="hi@newco.example")
        assert len(c.id) == 36
        assert c.email == "hi@newco.example"

    def test_create_sets_defaults(self, session: Session) -> None:
        repo = CustomerRepository(session)
        c = repo.create(external_id="defaults-cust", name="DefCo", email="d@def.example")
        assert c.plan_tier is PlanTier.FREE
        assert c.is_enterprise is False

    def test_get_returns_none_for_missing(self, session: Session) -> None:
        repo = CustomerRepository(session)
        assert repo.get("nonexistent-id") is None

    def test_get_returns_instance(self, customer: Customer) -> None:
        # Use the session the fixture used
        c = CustomerRepository(customer._sa_instance_state.session).get(customer.id)
        assert c is not None
        assert c.name == "Acme Corp"

    def test_get_by_returns_matching(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="gb-1", name="Alpha", email="a@alpha.example")
        repo.create(external_id="gb-2", name="Beta", email="b@beta.example")
        result = repo.get_by(external_id="gb-2")
        assert result is not None
        assert result.name == "Beta"

    def test_get_by_raises_on_bad_column(self, session: Session) -> None:
        repo = CustomerRepository(session)
        with pytest.raises(ValueError, match="has no column"):
            repo.get_by(nonexistent=True)

    def test_list_filters(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="l-1", name="A", email="a@a.example", plan_tier=PlanTier.FREE)
        repo.create(external_id="l-2", name="B", email="b@b.example", plan_tier=PlanTier.PRO)
        repo.create(external_id="l-3", name="C", email="c@c.example", plan_tier=PlanTier.FREE)
        results = repo.list(Customer.plan_tier == PlanTier.FREE)
        assert len(results) == 2

    def test_list_ordering_and_pagination(self, session: Session) -> None:
        repo = CustomerRepository(session)
        for i in range(5):
            repo.create(external_id=f"ord-{i}", name=f"C{i}", email=f"c{i}@e.example")
        results = repo.list(order_by="name", desc=True, limit=3, offset=0)
        assert len(results) == 3
        assert results[0].name == "C4"

    def test_count(self, session: Session) -> None:
        repo = CustomerRepository(session)
        assert repo.count() == 0
        repo.create(external_id="ct-1", name="Co1", email="c1@e.example")
        repo.create(external_id="ct-2", name="Co2", email="c2@e.example")
        assert repo.count() == 2

    def test_update(self, customer: Customer) -> None:
        repo = CustomerRepository(customer._sa_instance_state.session)
        repo.update(customer.id, name="Updated Corp")
        assert repo.get(customer.id).name == "Updated Corp"

    def test_update_raises_on_missing(self, session: Session) -> None:
        repo = CustomerRepository(session)
        with pytest.raises(ValueError, match="not found"):
            repo.update("missing-id", name="Nope")

    def test_delete_returns_true(self, customer: Customer) -> None:
        repo = CustomerRepository(customer._sa_instance_state.session)
        assert repo.delete(customer.id) is True

    def test_delete_returns_false_on_missing(self, session: Session) -> None:
        repo = CustomerRepository(session)
        assert repo.delete("missing-id") is False

    def test_get_or_create_existing(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="goc-1", name="Existing", email="e@e.example")
        instance, created = repo.get_or_create(lookup__external_id="goc-1", name="Ignored")
        assert created is False
        assert instance.name == "Existing"

    def test_get_or_create_new(self, session: Session) -> None:
        repo = CustomerRepository(session)
        instance, created = repo.get_or_create(
            lookup__external_id="goc-2", name="New", email="n@n.example"
        )
        assert created is True
        assert instance.name == "New"


# ── ProfileRepository ────────────────────────────────────────────────────────


class TestProfileRepository:
    def test_get_by_email(self, profile: Profile) -> None:
        repo = ProfileRepository(profile._sa_instance_state.session)
        found = repo.get_by_email("admin@clouddesk.demo")
        assert found is not None
        assert found.full_name == "Admin User"
        assert repo.get_by_email("missing@example.com") is None

    def test_list_active(self, session: Session) -> None:
        repo = ProfileRepository(session)
        repo.create(email="a@a.example", role=Role.VIEWER)
        repo.create(email="b@b.example", role=Role.AGENT, is_active=False)
        repo.create(email="c@c.example", role=Role.ADMIN)
        assert len(repo.list_active()) == 2

    def test_deactivate(self, session: Session) -> None:
        repo = ProfileRepository(session)
        p = repo.create(email="d@d.example", role=Role.VIEWER)
        deactivated = repo.deactivate(p.id)
        assert deactivated is not None
        assert deactivated.is_active is False
        assert repo.deactivate("nonexistent") is None


# ── CustomerRepository ───────────────────────────────────────────────────────


class TestCustomerRepository:
    def test_get_by_external_id(self, customer: Customer) -> None:
        repo = CustomerRepository(customer._sa_instance_state.session)
        assert repo.get_by_external_id("ext-cust-1").name == "Acme Corp"
        assert repo.get_by_external_id("unknown") is None

    def test_search_by_name(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="s1", name="Alphabet", email="a@a.example")
        repo.create(external_id="s2", name="Beta Co", email="b@b.example")
        results = repo.search("alpha")
        assert len(results) == 1
        assert results[0].name == "Alphabet"

    def test_search_by_email(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="s3", name="Gamma", email="gamma@example.com")
        results = repo.search("GAMMA")
        assert len(results) == 1

    def test_list_by_plan(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="p1", name="FreeCo", email="f@f.example", plan_tier=PlanTier.FREE)
        repo.create(external_id="p2", name="ProCo", email="p@p.example", plan_tier=PlanTier.PRO)
        repo.create(external_id="p3", name="BizCo", email="b@b.example", plan_tier=PlanTier.BUSINESS)
        assert len(repo.list_by_plan(PlanTier.PRO)) == 1

    def test_count_by_plan(self, session: Session) -> None:
        repo = CustomerRepository(session)
        repo.create(external_id="cp1", name="A", email="a@a.example", plan_tier=PlanTier.FREE)
        repo.create(external_id="cp2", name="B", email="b@b.example", plan_tier=PlanTier.PRO)
        repo.create(external_id="cp3", name="C", email="c@c.example", plan_tier=PlanTier.FREE)
        counts = repo.count_by_plan()
        assert counts.get("free") == 2
        assert counts.get("pro") == 1


# ── SubscriptionRepository ───────────────────────────────────────────────────


class TestSubscriptionRepository:
    def test_get_by_customer(self, session: Session, customer: Customer) -> None:
        repo = SubscriptionRepository(session)
        sub = repo.create(
            customer_id=customer.id,
            plan_tier=PlanTier.BUSINESS,
            seats=10,
            monthly_price=500.0,
        )
        assert repo.get_by_customer(customer.id).id == sub.id

    def test_list_active(self, session: Session) -> None:
        repo = SubscriptionRepository(session)
        repo.create(customer_id="c1", plan_tier=PlanTier.FREE, seats=1)
        repo.create(customer_id="c2", plan_tier=PlanTier.PRO, seats=5, status="canceled")
        assert len(repo.list_active()) == 1


# ── WorkspaceRepository ──────────────────────────────────────────────────────


class TestWorkspaceRepository:
    def test_list_by_customer(self, session: Session, customer: Customer) -> None:
        repo = WorkspaceRepository(session)
        repo.create(customer_id=customer.id, name="Main", storage_quota_bytes=100)
        repo.create(customer_id=customer.id, name="Dev", storage_quota_bytes=200)
        workspaces = repo.list_by_customer(customer.id)
        assert len(workspaces) == 2

    def test_get_by_name(self, session: Session, customer: Customer) -> None:
        repo = WorkspaceRepository(session)
        repo.create(customer_id=customer.id, name="Production", storage_quota_bytes=500)
        found = repo.get_by_name(customer.id, "Production")
        assert found is not None
        assert repo.get_by_name(customer.id, "Missing") is None


# ── ProductRepository ────────────────────────────────────────────────────────


class TestProductRepository:
    def test_get_by_slug(self, session: Session) -> None:
        repo = ProductRepository(session)
        repo.create(name="Cloud Storage", slug="cloud-storage", description="Files")
        found = repo.get_by_slug("cloud-storage")
        assert found is not None
        assert found.name == "Cloud Storage"


# ── TicketRepository ─────────────────────────────────────────────────────────


class TestTicketRepository:
    def test_get_by_reference(self, ticket: Ticket) -> None:
        repo = TicketRepository(ticket._sa_instance_state.session)
        assert repo.get_by_reference("CD-TEST-001").subject == "Test ticket subject"
        assert repo.get_by_reference("missing") is None

    def test_list_by_customer(self, session: Session, customer: Customer) -> None:
        repo = TicketRepository(session)
        for i in range(3):
            repo.create(
                reference=f"CD-C{i}",
                customer_id=customer.id,
                subject=f"Ticket {i}",
                body="body",
                category=Category.OTHER,
            )
        tickets = repo.list_by_customer(customer.id)
        assert len(tickets) == 3

    def test_list_by_status(self, session: Session, customer: Customer) -> None:
        repo = TicketRepository(session)
        repo.create(reference="CD-S1", customer_id=customer.id, subject="S1", body="b",
                    category=Category.OTHER, status=TicketStatus.IN_PROGRESS)
        repo.create(reference="CD-S2", customer_id=customer.id, subject="S2", body="b",
                    category=Category.OTHER, status=TicketStatus.NEW)
        repo.create(reference="CD-S3", customer_id=customer.id, subject="S3", body="b",
                    category=Category.OTHER, status=TicketStatus.RESOLVED)
        assert len(repo.list_by_status(TicketStatus.NEW)) == 1

    def test_list_open(self, session: Session, customer: Customer) -> None:
        repo = TicketRepository(session)
        repo.create(reference="CD-O1", customer_id=customer.id, subject="O1", body="b",
                    category=Category.OTHER, status=TicketStatus.NEW)
        repo.create(reference="CD-O2", customer_id=customer.id, subject="O2", body="b",
                    category=Category.OTHER, status=TicketStatus.RESOLVED)
        repo.create(reference="CD-O3", customer_id=customer.id, subject="O3", body="b",
                    category=Category.OTHER, status=TicketStatus.ESCALATED)
        open_tickets = repo.list_open()
        assert len(open_tickets) == 1
        assert open_tickets[0].reference == "CD-O1"

    def test_list_by_category(self, session: Session, customer: Customer) -> None:
        repo = TicketRepository(session)
        repo.create(reference="CD-CAT1", customer_id=customer.id, subject="Billing", body="b",
                    category=Category.BILLING)
        repo.create(reference="CD-CAT2", customer_id=customer.id, subject="Login", body="b",
                    category=Category.LOGIN_ISSUE)
        cats = repo.list_by_category(Category.LOGIN_ISSUE)
        assert len(cats) == 1
        assert cats[0].reference == "CD-CAT2"

    def test_update_status(self, ticket: Ticket) -> None:
        repo = TicketRepository(ticket._sa_instance_state.session)
        repo.update_status(ticket.id, TicketStatus.IN_PROGRESS)
        assert repo.get(ticket.id).status is TicketStatus.IN_PROGRESS

    def test_search(self, session: Session, customer: Customer) -> None:
        repo = TicketRepository(session)
        repo.create(reference="CD-SR1", customer_id=customer.id, subject="Login failed",
                    body="Cannot log in with SSO", category=Category.LOGIN_ISSUE)
        repo.create(reference="CD-SR2", customer_id=customer.id, subject="API timeout",
                    body="The sync job fails", category=Category.API_FAILURE)
        results = repo.search("SSO")
        assert len(results) == 1
        assert results[0].reference == "CD-SR1"

    def test_search_with_category(self, session: Session, customer: Customer) -> None:
        repo = TicketRepository(session)
        repo.create(reference="CD-SRC1", customer_id=customer.id, subject="API error 500",
                    body="Error", category=Category.API_FAILURE)
        repo.create(reference="CD-SRC2", customer_id=customer.id, subject="API rate limit",
                    body="429", category=Category.API_FAILURE)
        results = repo.search("API", category=Category.API_FAILURE)
        assert len(results) == 2


# ── TicketMessageRepository ──────────────────────────────────────────────────


class TestTicketMessageRepository:
    def test_list_by_ticket(self, session: Session, ticket: Ticket) -> None:
        repo = TicketMessageRepository(session)
        repo.create(ticket_id=ticket.id, author_type="customer", body="Hello",
                    is_internal=False)
        repo.create(ticket_id=ticket.id, author_type="agent", body="Internal note",
                    is_internal=True)
        repo.create(ticket_id=ticket.id, author_type="customer", body="Follow-up",
                    is_internal=False)
        messages = repo.list_by_ticket(ticket.id)
        assert len(messages) == 2  # internal excluded
        assert messages[0].body == "Hello"

    def test_list_by_ticket_include_internal(self, session: Session, ticket: Ticket) -> None:
        repo = TicketMessageRepository(session)
        repo.create(ticket_id=ticket.id, author_type="agent", body="Note", is_internal=True)
        all_msgs = repo.list_by_ticket(ticket.id, include_internal=True)
        assert len(all_msgs) == 1


# ── IncidentRepository ───────────────────────────────────────────────────────


class TestIncidentRepository:
    def test_list_open(self, session: Session) -> None:
        repo = IncidentRepository(session)
        repo.create(title="Incident A", severity=Severity.HIGH, status="investigating")
        repo.create(title="Incident B", severity=Severity.LOW, status="resolved")
        open_incidents = repo.list_open()
        assert len(open_incidents) == 1

    def test_get_current(self, session: Session) -> None:
        repo = IncidentRepository(session)
        repo.create(title="Critical", severity=Severity.CRITICAL, status="investigating")
        repo.create(title="Low", severity=Severity.LOW, status="investigating")
        current = repo.get_current()
        assert len(current) == 1


# ── SupportArticleRepository ─────────────────────────────────────────────────


class TestSupportArticleRepository:
    def test_get_by_slug(self, session: Session) -> None:
        repo = SupportArticleRepository(session)
        repo.create(slug="sso-setup", title="SSO Setup", body="How to configure SSO.")
        found = repo.get_by_slug("sso-setup")
        assert found is not None
        assert found.title == "SSO Setup"

    def test_list_published(self, session: Session) -> None:
        repo = SupportArticleRepository(session)
        repo.create(slug="a1", title="Article 1", body="B1", is_published=True)
        repo.create(slug="a2", title="Article 2", body="B2", is_published=False)
        assert len(repo.list_published()) == 1

    def test_search(self, session: Session) -> None:
        repo = SupportArticleRepository(session)
        repo.create(slug="rate-limit", title="Rate Limits", body="API rate limit info",
                    is_published=True)
        repo.create(slug="mfa", title="MFA Recovery", body="Steps to recover MFA",
                    is_published=True)
        repo.create(slug="draft", title="Draft Article", body="Unpublished", is_published=False)
        results = repo.search("rate limit")
        assert len(results) == 1


# ── WorkflowRunRepository ────────────────────────────────────────────────────


class TestWorkflowRunRepository:
    def test_get_by_thread(self, workflow_run: WorkflowRun) -> None:
        repo = WorkflowRunRepository(workflow_run._sa_instance_state.session)
        assert repo.get_by_thread("thread-abc-123").id == workflow_run.id

    def test_list_by_ticket(self, session: Session, ticket: Ticket) -> None:
        repo = WorkflowRunRepository(session)
        repo.create(ticket_id=ticket.id, thread_id="t1", state={"s": 1})
        repo.create(ticket_id=ticket.id, thread_id="t2", state={"s": 2})
        runs = repo.list_by_ticket(ticket.id)
        assert len(runs) == 2

    def test_get_latest_for_ticket(self, session: Session, ticket: Ticket) -> None:
        repo = WorkflowRunRepository(session)
        # Explicit created_at keeps the ordering deterministic (no sleeps).
        repo.create(
            ticket_id=ticket.id,
            thread_id="first",
            state={"v": 1},
            created_at=datetime(2026, 1, 1, 0, 0, 0),
        )
        repo.create(
            ticket_id=ticket.id,
            thread_id="latest",
            state={"v": 2},
            created_at=datetime(2026, 1, 2, 0, 0, 0),
        )
        result = repo.get_latest_for_ticket(ticket.id)
        assert result.thread_id == "latest"

    def test_mark_finished(self, workflow_run: WorkflowRun) -> None:
        repo = WorkflowRunRepository(workflow_run._sa_instance_state.session)
        repo.mark_finished(workflow_run.id)
        updated = repo.get(workflow_run.id)
        assert updated.status == "completed"
        assert updated.finished_at is not None

    def test_mark_error(self, workflow_run: WorkflowRun) -> None:
        repo = WorkflowRunRepository(workflow_run._sa_instance_state.session)
        repo.mark_error(workflow_run.id, "Something broke")
        updated = repo.get(workflow_run.id)
        assert updated.status == "error"
        assert "broke" in updated.error
        assert updated.finished_at is not None

    def test_update_state(self, workflow_run: WorkflowRun) -> None:
        repo = WorkflowRunRepository(workflow_run._sa_instance_state.session)
        repo.update_state(workflow_run.id, {"phase": "resolved", "answer": "done"})
        assert repo.get(workflow_run.id).state["phase"] == "resolved"


# ── WorkflowEventRepository ──────────────────────────────────────────────────


class TestWorkflowEventRepository:
    def test_list_by_run(self, session: Session, workflow_run: WorkflowRun) -> None:
        repo = WorkflowEventRepository(session)
        repo.create(run_id=workflow_run.id, sequence=0, node="understand",
                    event_type="node_started")
        repo.create(run_id=workflow_run.id, sequence=1, node="understand",
                    event_type="node_completed")
        events = repo.list_by_run(workflow_run.id)
        assert len(events) == 2
        assert events[0].sequence == 0

    def test_append_event_auto_sequences(self, session: Session, workflow_run: WorkflowRun) -> None:
        repo = WorkflowEventRepository(session)
        e1 = repo.append_event(run_id=workflow_run.id, node="a", event_type="start")
        assert e1.sequence == 0
        e2 = repo.append_event(run_id=workflow_run.id, node="a", event_type="end")
        assert e2.sequence == 1

    def test_get_costs(self, session: Session, workflow_run: WorkflowRun) -> None:
        repo = WorkflowEventRepository(session)
        repo.create(run_id=workflow_run.id, sequence=0, node="n", event_type="llm",
                    tokens_in=100, tokens_out=50, cost_usd=0.002)
        repo.create(run_id=workflow_run.id, sequence=1, node="n", event_type="llm",
                    tokens_in=200, tokens_out=100, cost_usd=0.004)
        costs = repo.get_costs(workflow_run.id)
        assert costs["tokens_in"] == 300
        assert costs["tokens_out"] == 150
        assert costs["cost_usd"] == pytest.approx(0.006, rel=1e-6)


# ── ResolutionActionRepository ───────────────────────────────────────────────


class TestResolutionActionRepository:
    def test_list_by_ticket(self, session: Session, ticket: Ticket) -> None:
        repo = ResolutionActionRepository(session)
        repo.create(ticket_id=ticket.id, action_type="update_ticket", payload={})
        repo.create(ticket_id=ticket.id, action_type="create_refund", payload={})
        actions = repo.list_by_ticket(ticket.id)
        assert len(actions) == 2

    def test_list_pending_approval(self, session: Session, ticket: Ticket) -> None:
        repo = ResolutionActionRepository(session)
        repo.create(ticket_id=ticket.id, action_type="refund", requires_approval=True,
                    status="planned")
        repo.create(ticket_id=ticket.id, action_type="update", requires_approval=False,
                    status="planned")
        pending = repo.list_pending_approval()
        assert len(pending) == 1


# ── ApprovalRequestRepository ────────────────────────────────────────────────


class TestApprovalRequestRepository:
    def test_list_pending(self, session: Session, workflow_run: WorkflowRun) -> None:
        repo = ApprovalRequestRepository(session)
        repo.create(run_id=workflow_run.id, ticket_id=workflow_run.ticket_id,
                    reason="Refund $100", status="pending")
        repo.create(run_id=workflow_run.id, ticket_id=workflow_run.ticket_id,
                    reason="Approved", status="approved")
        assert len(repo.list_pending()) == 1

    def test_approve(self, session: Session, workflow_run: WorkflowRun) -> None:
        repo = ApprovalRequestRepository(session)
        req = repo.create(run_id=workflow_run.id, ticket_id=workflow_run.ticket_id,
                          reason="Test", status="pending")
        approved = repo.approve(req.id, "agent-1", note="OK")
        assert approved.status == "approved"
        assert approved.decided_by == "agent-1"
        assert approved.decision_note == "OK"

    def test_reject(self, session: Session, workflow_run: WorkflowRun) -> None:
        repo = ApprovalRequestRepository(session)
        req = repo.create(run_id=workflow_run.id, ticket_id=workflow_run.ticket_id,
                          reason="Test", status="pending")
        rejected = repo.reject(req.id, "agent-1", note="Denied")
        assert rejected.status == "rejected"


# ── EscalationRepository ─────────────────────────────────────────────────────


class TestEscalationRepository:
    def test_list_by_ticket(self, session: Session, ticket: Ticket) -> None:
        repo = EscalationRepository(session)
        repo.create(ticket_id=ticket.id, team="security", reason="Breach", status="open")
        escs = repo.list_by_ticket(ticket.id)
        assert len(escs) == 1

    def test_list_open(self, session: Session, ticket: Ticket) -> None:
        repo = EscalationRepository(session)
        repo.create(ticket_id=ticket.id, team="legal", reason="GDPR", status="open")
        repo.create(ticket_id=ticket.id, team="billing", reason="Dispute", status="resolved")
        assert len(repo.list_open()) == 1


# ── CustomerMemoryRepository ─────────────────────────────────────────────────


class TestCustomerMemoryRepository:
    def test_list_by_customer(self, session: Session, customer: Customer) -> None:
        repo = CustomerMemoryRepository(session)
        repo.create(customer_id=customer.id, kind=MemoryNoteKind.PAST_ISSUE,
                    content="Had login trouble")
        repo.create(customer_id=customer.id, kind=MemoryNoteKind.PREFERENCE,
                    content="Prefers email")
        notes = repo.list_by_customer(customer.id)
        assert len(notes) == 2

    def test_list_by_kind(self, session: Session, customer: Customer) -> None:
        repo = CustomerMemoryRepository(session)
        repo.create(customer_id=customer.id, kind=MemoryNoteKind.PREFERENCE,
                    content="Likes chat")
        repo.create(customer_id=customer.id, kind=MemoryNoteKind.PAST_ISSUE,
                    content="API outage")
        prefs = repo.list_by_kind(customer.id, "preference")
        assert len(prefs) == 1


# ── AuditLogRepository ───────────────────────────────────────────────────────


class TestAuditLogRepository:
    def test_list_by_actor(self, session: Session) -> None:
        repo = AuditLogRepository(session)
        repo.create(actor_id="a1", action="ticket.update", resource_type="ticket",
                    resource_id="t1")
        repo.create(actor_id="a1", action="ticket.delete", resource_type="ticket",
                    resource_id="t2")
        repo.create(actor_id="a2", action="ticket.create", resource_type="ticket",
                    resource_id="t3")
        logs = repo.list_by_actor("a1")
        assert len(logs) == 2

    def test_list_by_resource(self, session: Session) -> None:
        repo = AuditLogRepository(session)
        repo.create(actor_id="a1", action="update", resource_type="customer",
                    resource_id="cust-1")
        repo.create(actor_id="a2", action="view", resource_type="customer",
                    resource_id="cust-1")
        repo.create(actor_id="a3", action="delete", resource_type="ticket",
                    resource_id="t-1")
        logs = repo.list_by_resource("customer", "cust-1")
        assert len(logs) == 2