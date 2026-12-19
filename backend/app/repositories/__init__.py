"""Repository layer — all SQL via SQLAlchemy, no LLM calls (CLAUDE.md §4.2).

Repositories in this package are the only code that talks to the database.
They receive a ``Session`` at construction time; every method returns a domain
model or a plain dict/list.  No repository imports ``agents/`` or ``core/llm``,
so the layering rule is enforced by import alone.

Usage::

    from backend.app.repositories import CustomerRepository

    repo = CustomerRepository(session)
    customer = repo.get_by_external_id("cust-42")

Available repositories (via :mod:`backend.app.repositories`)::

    ProfileRepository
    CustomerRepository
    SubscriptionRepository
    WorkspaceRepository
    ProductRepository
    TicketRepository
    TicketMessageRepository
    IncidentRepository
    SupportArticleRepository
    WorkflowRunRepository
    WorkflowEventRepository
    ResolutionActionRepository
    ApprovalRequestRepository
    EscalationRepository
    CustomerMemoryRepository
    AuditLogRepository
"""

from backend.app.repositories.base import BaseRepository
from backend.app.repositories.repositories import (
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

__all__ = [
    "ApprovalRequestRepository",
    "AuditLogRepository",
    "BaseRepository",
    "CustomerMemoryRepository",
    "CustomerRepository",
    "EscalationRepository",
    "IncidentRepository",
    "ProductRepository",
    "ProfileRepository",
    "ResolutionActionRepository",
    "SubscriptionRepository",
    "SupportArticleRepository",
    "TicketMessageRepository",
    "TicketRepository",
    "WorkflowEventRepository",
    "WorkflowRunRepository",
    "WorkspaceRepository",
]