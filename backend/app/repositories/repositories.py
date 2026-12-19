"""Concrete repositories for every CloudDesk entity.

Each class extends :class:`BaseRepository[T]` and adds domain-specific
queries.  No repository imports ``agents/`` or ``core/llm``, enforcing the
layering rule of CLAUDE.md §4.2.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select

from backend.app.models.entities import (
    ApprovalRequest,
    AuditLog,
    Customer,
    CustomerMemory,
    Escalation,
    Incident,
    Product,
    Profile,
    ResolutionAction,
    Subscription,
    SupportArticle,
    Ticket,
    TicketMessage,
    WorkflowEvent,
    WorkflowRun,
    Workspace,
)
from backend.app.repositories.base import BaseRepository
from backend.app.schemas.common import Category, TicketStatus

# ── Identity & accounts ──────────────────────────────────────────────────────


class ProfileRepository(BaseRepository[Profile]):
    """App user (agent/admin/viewer)."""

    model = Profile

    def get_by_email(self, email: str) -> Profile | None:
        """Find a profile by email address (unique key)."""
        return self.get_by(email=email)

    def list_active(self) -> list[Profile]:
        """Return currently active profiles."""
        return self.list(Profile.is_active.is_(True), order_by="email")

    def deactivate(self, id: str) -> Profile | None:
        """Set ``is_active`` to ``False``.  Returns ``None`` if not found."""
        instance = self.get(id)
        if instance is None:
            return None
        instance.is_active = False
        self.session.flush()
        return instance


class CustomerRepository(BaseRepository[Customer]):
    """CloudDesk company account (F4 context root)."""

    model = Customer

    def get_by_external_id(self, external_id: str) -> Customer | None:
        """Find a customer by their external id (e.g. a billing system id)."""
        return self.get_by(external_id=external_id)

    def search(self, query: str, limit: int = 20) -> list[Customer]:
        """Full-text-ish search across name, email and company.

        Uses ``ILIKE`` / ``LOWER`` so it works on both SQLite and Postgres.
        """
        pattern = f"%{query}%"
        stmt = select(Customer).where(
            or_(
                func.lower(Customer.name).like(func.lower(pattern)),
                func.lower(Customer.email).like(func.lower(pattern)),
                func.lower(Customer.company).like(func.lower(pattern)),
            )
        ).limit(limit)
        return list(self.session.scalars(stmt).all())

    def list_by_plan(self, plan: str, limit: int = 50) -> list[Customer]:
        """All customers on a specific plan tier."""
        return self.list(Customer.plan_tier == plan, limit=limit, order_by="name")

    def count_by_plan(self) -> dict[str, int]:
        """Return a dict of plan_tier → customer count."""
        rows = (
            self.session.query(Customer.plan_tier, func.count(Customer.id))
            .group_by(Customer.plan_tier)
            .all()
        )
        return {row[0]: row[1] for row in rows}


class SubscriptionRepository(BaseRepository[Subscription]):
    """Billing plan attached to a customer."""

    model = Subscription

    def get_by_customer(self, customer_id: str) -> Subscription | None:
        """Return the (single) subscription for a customer."""
        return self.get_by(customer_id=customer_id)

    def list_active(self) -> list[Subscription]:
        """Subscriptions with status ``active``."""
        return self.list(Subscription.status == "active", order_by="created_at")


class WorkspaceRepository(BaseRepository[Workspace]):
    """A collaboration workspace inside a customer account."""

    model = Workspace

    def list_by_customer(self, customer_id: str) -> list[Workspace]:
        """All workspaces for a customer."""
        return self.list(Workspace.customer_id == customer_id, order_by="name")

    def get_by_name(self, customer_id: str, name: str) -> Workspace | None:
        """Find a workspace within a customer by name."""
        return self.get_by(customer_id=customer_id, name=name)


class ProductRepository(BaseRepository[Product]):
    """CloudDesk product surface."""

    model = Product

    def get_by_slug(self, slug: str) -> Product | None:
        """Find a product by its URL-safe slug."""
        return self.get_by(slug=slug)


# ── Tickets and messages ─────────────────────────────────────────────────────


class TicketRepository(BaseRepository[Ticket]):
    """A support ticket (F1/F2/F3)."""

    model = Ticket

    def get_by_reference(self, reference: str) -> Ticket | None:
        """Find by human-readable reference like ``CD-1001``."""
        return self.get_by(reference=reference)

    def list_by_customer(
        self, customer_id: str, limit: int = 50
    ) -> list[Ticket]:
        """Most recent tickets for a customer."""
        return self.list(
            Ticket.customer_id == customer_id,
            order_by="created_at",
            desc=True,
            limit=limit,
        )

    def list_by_status(self, status: TicketStatus, limit: int = 50) -> list[Ticket]:
        """Tickets in a given state."""
        return self.list(Ticket.status == status, order_by="created_at", limit=limit)

    def list_open(self, limit: int = 50) -> list[Ticket]:
        """Tickets that are not resolved, escalated or closed."""
        return self.list(
            Ticket.status.notin_(
                {TicketStatus.RESOLVED, TicketStatus.ESCALATED, TicketStatus.CLOSED}
            ),
            order_by="created_at",
            desc=True,
            limit=limit,
        )

    def list_by_category(
        self, category: Category, limit: int = 50
    ) -> list[Ticket]:
        """Tickets in a specific category."""
        return self.list(
            Ticket.category == category, order_by="created_at", desc=True, limit=limit
        )

    def update_status(self, id: str, status: TicketStatus) -> Ticket:
        """Convenience: set status and flush."""
        return self.update(id, status=status)

    def search(
        self,
        query: str,
        limit: int = 20,
        category: Category | None = None,
    ) -> list[Ticket]:
        """Search tickets by subject or body text.

        Works across SQLite and Postgres via ``LOWER LIKE``.
        """
        pattern = f"%{query.lower()}%"
        stmt = select(Ticket).where(
            or_(
                func.lower(Ticket.subject).like(pattern),
                func.lower(Ticket.body).like(pattern),
            )
        )
        if category is not None:
            stmt = stmt.where(Ticket.category == category)
        stmt = stmt.order_by(Ticket.created_at.desc()).limit(limit)
        return list(self.session.scalars(stmt).all())


class TicketMessageRepository(BaseRepository[TicketMessage]):
    """One message on a ticket thread."""

    model = TicketMessage

    def list_by_ticket(
        self, ticket_id: str, include_internal: bool = False
    ) -> list[TicketMessage]:
        """Messages for a ticket, oldest first.

        If ``include_internal`` is ``False``, internal notes are filtered out.
        """
        filters = [TicketMessage.ticket_id == ticket_id]
        if not include_internal:
            filters.append(TicketMessage.is_internal.is_(False))
        return self.list(*filters, order_by="created_at")


class IncidentRepository(BaseRepository[Incident]):
    """A service incident tickets can be attached to."""

    model = Incident

    def list_open(self) -> list[Incident]:
        """Incidents that are not resolved."""
        return self.list(
            Incident.status != "resolved", order_by="started_at", desc=True
        )

    def get_current(self) -> list[Incident]:
        """Shortcut: open, high/critical incidents (for ``check_service_status``)."""
        return self.list(
            Incident.status != "resolved",
            Incident.severity.in_({"high", "critical"}),
            order_by="started_at",
            desc=True,
        )


# ── Knowledge ────────────────────────────────────────────────────────────────


class SupportArticleRepository(BaseRepository[SupportArticle]):
    """A knowledge-base article (F5 source of RAG evidence)."""

    model = SupportArticle

    def get_by_slug(self, slug: str) -> SupportArticle | None:
        """Find an article by its URL-safe slug."""
        return self.get_by(slug=slug)

    def list_published(self) -> list[SupportArticle]:
        """Articles with ``is_published=True``."""
        return self.list(
            SupportArticle.is_published.is_(True), order_by="title"
        )

    def search(self, query: str) -> list[SupportArticle]:
        """Search published articles by title or body text."""
        pattern = f"%{query.lower()}%"
        stmt = select(SupportArticle).where(
            SupportArticle.is_published.is_(True),
            or_(
                func.lower(SupportArticle.title).like(pattern),
                func.lower(SupportArticle.body).like(pattern),
            ),
        ).order_by(SupportArticle.title).limit(20)
        return list(self.session.scalars(stmt).all())


# ── Workflow-as-data ─────────────────────────────────────────────────────────


class WorkflowRunRepository(BaseRepository[WorkflowRun]):
    """One workflow execution (state as JSON, F13)."""

    model = WorkflowRun

    def get_by_thread(self, thread_id: str) -> WorkflowRun | None:
        """Find by LangGraph thread id."""
        return self.get_by(thread_id=thread_id)

    def list_by_ticket(
        self, ticket_id: str, limit: int = 10
    ) -> list[WorkflowRun]:
        """All runs for a ticket, newest first."""
        return self.list(
            WorkflowRun.ticket_id == ticket_id,
            order_by="created_at",
            desc=True,
            limit=limit,
        )

    def get_latest_for_ticket(self, ticket_id: str) -> WorkflowRun | None:
        """The most recent run for a ticket."""
        runs = self.list(
            WorkflowRun.ticket_id == ticket_id,
            order_by="created_at",
            desc=True,
            limit=1,
        )
        return runs[0] if runs else None

    def update_state(self, id: str, state: dict[str, Any]) -> WorkflowRun:
        """Persist the JSON state blob."""
        return self.update(id, state=state)

    def mark_finished(self, id: str) -> WorkflowRun:
        """Set status to ``completed`` (or ``error``), fill ``finished_at``."""
        now = self._now()
        return self.update(id, status="completed", finished_at=now)

    def mark_error(self, id: str, error: str) -> WorkflowRun:
        """Set status to ``error`` with the error message."""
        now = self._now()
        return self.update(id, status="error", error=error, finished_at=now)


class WorkflowEventRepository(BaseRepository[WorkflowEvent]):
    """One node/tool/LLM event inside a run (F13 observability)."""

    model = WorkflowEvent

    def list_by_run(
        self, run_id: str, limit: int = 200
    ) -> list[WorkflowEvent]:
        """Events for a run, ordered by sequence."""
        return self.list(
            WorkflowEvent.run_id == run_id,
            order_by="sequence",
            limit=limit,
        )

    def append_event(self, run_id: str, **kwargs: Any) -> WorkflowEvent:
        """Create a new event, auto-assigning the next sequence number.

        Sequence numbers are 0-based per run.
        """
        last_seq = self.session.scalar(
            select(func.max(WorkflowEvent.sequence)).where(
                WorkflowEvent.run_id == run_id
            )
        )
        next_seq = 0 if last_seq is None else last_seq + 1
        return self.create(run_id=run_id, sequence=next_seq, **kwargs)

    def get_costs(self, run_id: str) -> dict[str, float]:
        """Aggregate token and cost info for a run."""
        rows = (
            self.session.query(
                func.sum(WorkflowEvent.tokens_in),
                func.sum(WorkflowEvent.tokens_out),
                func.sum(WorkflowEvent.cost_usd),
            )
            .filter(WorkflowEvent.run_id == run_id)
            .one()
        )
        return {
            "tokens_in": rows[0] or 0,
            "tokens_out": rows[1] or 0,
            "cost_usd": rows[2] or 0.0,
        }


class ResolutionActionRepository(BaseRepository[ResolutionAction]):
    """An action a resolution plan wants to take (F8/F9)."""

    model = ResolutionAction

    def list_by_ticket(self, ticket_id: str) -> list[ResolutionAction]:
        """Actions planned for a ticket."""
        return self.list(
            ResolutionAction.ticket_id == ticket_id, order_by="created_at"
        )

    def list_pending_approval(self) -> list[ResolutionAction]:
        """Actions waiting for human sign-off."""
        return self.list(
            ResolutionAction.requires_approval.is_(True),
            ResolutionAction.status == "planned",
            order_by="created_at",
        )


class ApprovalRequestRepository(BaseRepository[ApprovalRequest]):
    """A human-approval gate for a consequential action (F9)."""

    model = ApprovalRequest

    def list_pending(self) -> list[ApprovalRequest]:
        """Approval requests that have not been decided."""
        return self.list(
            ApprovalRequest.status == "pending", order_by="created_at"
        )

    def list_by_ticket(self, ticket_id: str) -> list[ApprovalRequest]:
        """Approval requests for a given ticket."""
        return self.list(
            ApprovalRequest.ticket_id == ticket_id, order_by="created_at"
        )

    def approve(
        self, id: str, approved_by: str, note: str | None = None
    ) -> ApprovalRequest:
        """Mark as approved and record who decided."""
        now = self._now()
        return self.update(
            id,
            status="approved",
            decided_by=approved_by,
            decision_note=note,
            decided_at=now,
        )

    def reject(
        self, id: str, rejected_by: str, note: str | None = None
    ) -> ApprovalRequest:
        """Mark as rejected and record who decided."""
        now = self._now()
        return self.update(
            id,
            status="rejected",
            decided_by=rejected_by,
            decision_note=note,
            decided_at=now,
        )


class EscalationRepository(BaseRepository[Escalation]):
    """Escalation of a ticket to a named team (F10)."""

    model = Escalation

    def list_by_ticket(self, ticket_id: str) -> list[Escalation]:
        """Escalations for a given ticket."""
        return self.list(
            Escalation.ticket_id == ticket_id, order_by="created_at"
        )

    def list_open(self) -> list[Escalation]:
        """Escalations that have not been resolved."""
        return self.list(Escalation.status == "open", order_by="created_at")


# ── Memory and audit ─────────────────────────────────────────────────────────


class CustomerMemoryRepository(BaseRepository[CustomerMemory]):
    """Long-term customer memory (F11)."""

    model = CustomerMemory

    def list_by_customer(
        self, customer_id: str, limit: int = 20
    ) -> list[CustomerMemory]:
        """Most recent memory notes for a customer."""
        return self.list(
            CustomerMemory.customer_id == customer_id,
            order_by="created_at",
            desc=True,
            limit=limit,
        )

    def list_by_kind(
        self, customer_id: str, kind: str
    ) -> list[CustomerMemory]:
        """Filter memory notes by type."""
        return self.list(
            CustomerMemory.customer_id == customer_id,
            CustomerMemory.kind == kind,
            order_by="created_at",
            desc=True,
        )


class AuditLogRepository(BaseRepository[AuditLog]):
    """Append-only audit of every state-changing request (N6)."""

    model = AuditLog

    def list_by_actor(
        self, actor_id: str, limit: int = 50
    ) -> list[AuditLog]:
        """Audit trail for a specific actor."""
        return self.list(
            AuditLog.actor_id == actor_id,
            order_by="created_at",
            desc=True,
            limit=limit,
        )

    def list_by_resource(
        self, resource_type: str, resource_id: str, limit: int = 50
    ) -> list[AuditLog]:
        """Audit trail for a specific resource."""
        return self.list(
            AuditLog.resource_type == resource_type,
            AuditLog.resource_id == resource_id,
            order_by="created_at",
            desc=True,
            limit=limit,
        )