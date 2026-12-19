"""SQLAlchemy 2 models for CloudDesk (CLAUDE.md §6).

Portable by design: ``JSON`` (never JSONB) and ``String(36)`` UUIDs, so the
same code runs on SQLite (demo) and Postgres/Supabase (cloud). Postgres-only
features (RLS, ``updated_at`` triggers) live in ``database/schema.sql`` and are
added by P2-2 — they are deliberately absent here.

16 tables, matching the CLAUDE.md §6 list:
profiles, customers, subscriptions, workspaces, products, tickets,
ticket_messages, support_articles, incidents, workflow_runs, workflow_events,
resolution_actions, approval_requests, escalations, customer_memory, audit_logs.

Enums come from ``backend/app/schemas/common.py`` (single source of truth).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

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


def _new_uuid() -> str:
    """Default id factory: a 36-char UUID string (portable across engines)."""
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    """Timezone-aware UTC now (SQLite stores naive, Postgres timestamptz)."""
    return datetime.now(UTC)


def enum_column(enum_cls: type[StrEnum], length: int) -> Enum:
    """A column that stores an enum as ``VARCHAR(length)`` but loads it back as
    a member of ``enum_cls``.

    ``native_enum=False`` keeps the DDL portable — Postgres gets ``VARCHAR``
    rather than a ``CREATE TYPE``, so ``database/schema.sql`` (P2-2) stays plain
    DDL and the same models run on SQLite. Without it the attribute would come
    back as a bare ``str`` and callers would compare a ``str`` against an enum
    member (``ticket.category is Category.BILLING`` would be False).
    """
    return Enum(enum_cls, native_enum=False, length=length)


class Base(DeclarativeBase):
    """Declarative base for every CloudDesk entity."""


# ── Identity and accounts ──────────────────────────────────────────────────


class Profile(Base):
    """App user (agent/admin/viewer); mirrors Supabase ``auth.users``."""

    __tablename__ = "profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(200))
    role: Mapped[Role] = mapped_column(
        enum_column(Role, 20), nullable=False, default=Role.VIEWER
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


class Customer(Base):
    """A CloudDesk company account (F4 context root)."""

    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    external_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    company: Mapped[str | None] = mapped_column(String(200))
    plan_tier: Mapped[PlanTier] = mapped_column(
        enum_column(PlanTier, 20), nullable=False, default=PlanTier.FREE
    )
    is_enterprise: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    tickets: Mapped[list[Ticket]] = relationship(back_populates="customer")
    subscription: Mapped[Subscription | None] = relationship(back_populates="customer")
    memory_notes: Mapped[list[CustomerMemory]] = relationship(back_populates="customer")


class Subscription(Base):
    """Billing plan attached to a customer."""

    __tablename__ = "subscriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id"), nullable=False
    )
    plan_tier: Mapped[PlanTier] = mapped_column(enum_column(PlanTier, 20), nullable=False)
    seats: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    monthly_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    customer: Mapped[Customer] = relationship(back_populates="subscription")


class Workspace(Base):
    """A collaboration workspace inside a customer account."""

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    region: Mapped[str] = mapped_column(String(40), nullable=False, default="us-east-1")
    storage_used_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_quota_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    tickets: Mapped[list[Ticket]] = relationship(back_populates="workspace")


class Product(Base):
    """CloudDesk product surface a ticket can belong to."""

    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


# ── Tickets and messages ───────────────────────────────────────────────────


class Ticket(Base):
    """A support ticket (F1/F2/F3)."""

    __tablename__ = "tickets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    reference: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id"), nullable=False
    )
    workspace_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("workspaces.id")
    )
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[Category] = mapped_column(enum_column(Category, 30), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TicketStatus] = mapped_column(
        enum_column(TicketStatus, 30), nullable=False, default=TicketStatus.NEW
    )
    severity: Mapped[Severity] = mapped_column(
        enum_column(Severity, 20), nullable=False, default=Severity.LOW
    )
    severity_reason: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[Channel] = mapped_column(
        enum_column(Channel, 20), nullable=False, default=Channel.WEB
    )
    incident_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("incidents.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    customer: Mapped[Customer] = relationship(back_populates="tickets")
    workspace: Mapped[Workspace | None] = relationship(back_populates="tickets")
    messages: Mapped[list[TicketMessage]] = relationship(
        back_populates="ticket", order_by="TicketMessage.created_at"
    )
    workflow_runs: Mapped[list[WorkflowRun]] = relationship(back_populates="ticket")

    __table_args__ = (Index("ix_tickets_status", "status"),)


class TicketMessage(Base):
    """One message on a ticket thread (customer inbound, agent reply, note)."""

    __tablename__ = "ticket_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    ticket_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tickets.id"), nullable=False
    )
    author_type: Mapped[str] = mapped_column(String(20), nullable=False)
    author_id: Mapped[str | None] = mapped_column(String(36))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    ticket: Mapped[Ticket] = relationship(back_populates="messages")

    __table_args__ = (Index("ix_ticket_messages_ticket", "ticket_id"),)


class Incident(Base):
    """A service incident tickets can be attached to."""

    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[Severity] = mapped_column(enum_column(Severity, 20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="investigating")
    affected_products: Mapped[list[str] | None] = mapped_column(JSON)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


# ── Knowledge and workflow-as-data ─────────────────────────────────────────


class SupportArticle(Base):
    """A knowledge-base article (source of RAG evidence, F5)."""

    __tablename__ = "support_articles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    slug: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String(30))
    tags: Mapped[list[str] | None] = mapped_column(JSON)
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )


class WorkflowRun(Base):
    """One workflow execution; ``state`` holds the full WorkflowState (F13)."""

    __tablename__ = "workflow_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    ticket_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tickets.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    state: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    ticket: Mapped[Ticket] = relationship(back_populates="workflow_runs")
    events: Mapped[list[WorkflowEvent]] = relationship(
        back_populates="run", order_by="WorkflowEvent.sequence"
    )

    __table_args__ = (Index("ix_workflow_runs_ticket", "ticket_id"),)


class WorkflowEvent(Base):
    """One node/tool/LLM event inside a run (F13 observability)."""

    __tablename__ = "workflow_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_runs.id"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    node: Mapped[str] = mapped_column(String(60), nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    run: Mapped[WorkflowRun] = relationship(back_populates="events")

    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="uq_workflow_events_run_sequence"),
    )


class ResolutionAction(Base):
    """An action a resolution plan wants to take (F8/F9)."""

    __tablename__ = "resolution_actions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    ticket_id: Mapped[str] = mapped_column(String(36), nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("workflow_runs.id"))
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="planned")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (Index("ix_resolution_actions_ticket", "ticket_id"),)


class ApprovalRequest(Base):
    """A human-approval gate for a consequential action (F9)."""

    __tablename__ = "approval_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("workflow_runs.id"), nullable=False
    )
    action_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("resolution_actions.id")
    )
    ticket_id: Mapped[str] = mapped_column(String(36), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending"
    )
    decided_by: Mapped[str | None] = mapped_column(String(36))
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (Index("ix_approval_requests_ticket", "ticket_id"),)


class Escalation(Base):
    """Escalation of a ticket to a named team (F10)."""

    __tablename__ = "escalations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    ticket_id: Mapped[str] = mapped_column(String(36), nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("workflow_runs.id"))
    team: Mapped[str] = mapped_column(String(60), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    assigned_to: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (Index("ix_escalations_ticket", "ticket_id"),)


# ── Memory and audit ───────────────────────────────────────────────────────


class CustomerMemory(Base):
    """Long-term customer memory (F11). Notes never store secrets (N7)."""

    __tablename__ = "customer_memory"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    customer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("customers.id"), nullable=False
    )
    kind: Mapped[MemoryNoteKind] = mapped_column(enum_column(MemoryNoteKind, 20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    customer: Mapped[Customer] = relationship(back_populates="memory_notes")

    __table_args__ = (Index("ix_customer_memory_customer", "customer_id"),)


class AuditLog(Base):
    """Append-only audit of every state-changing request (N6)."""

    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    actor_id: Mapped[str | None] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(36))
    request_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (Index("ix_audit_logs_actor", "actor_id"),)


__all__ = [
    "ApprovalRequest",
    "AuditLog",
    "Base",
    "Customer",
    "CustomerMemory",
    "Escalation",
    "Incident",
    "Product",
    "Profile",
    "ResolutionAction",
    "Subscription",
    "SupportArticle",
    "Ticket",
    "TicketMessage",
    "WorkflowEvent",
    "WorkflowRun",
    "Workspace",
]