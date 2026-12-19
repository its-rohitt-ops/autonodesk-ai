"""Shared enums for the CloudDesk domain (CLAUDE.md §5).

`Category` lives here because the spec pins it: "Categories (exactly 10) ...
Defined in `backend/app/schemas/common.py`. Any new category must be added
there first." The SQLAlchemy models in `backend/app/models/entities.py` and
the Pydantic schemas in later phases both import from this module, so there is
exactly one definition of each enum.

Every enum is `str`-based (a `str`+`enum.Enum` mixin) so values serialise to
plain strings in JSON, logs and Pydantic without extra converters.
"""

from __future__ import annotations

from enum import Enum


class StrEnum(str, Enum):
    """String enum: members compare and serialise as plain strings."""

    def __str__(self) -> str:
        return self.value


class Category(StrEnum):
    """Ticket categories — exactly 10 (CLAUDE.md §5). Do not add one without
    updating this file first."""

    LOGIN_ISSUE = "login_issue"
    BILLING = "billing"
    API_FAILURE = "api_failure"
    WORKSPACE_PERMISSIONS = "workspace_permissions"
    STORAGE_QUOTA = "storage_quota"
    INTEGRATION = "integration"
    FEATURE_REQUEST = "feature_request"
    ACCOUNT = "account"
    SECURITY = "security"
    OTHER = "other"


class TicketStatus(StrEnum):
    """Ticket lifecycle states (CLAUDE.md §5)."""

    NEW = "new"
    IN_PROGRESS = "in_progress"
    WAITING_ON_CUSTOMER = "waiting_on_customer"
    WAITING_ON_APPROVAL = "waiting_on_approval"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"


class Severity(StrEnum):
    """Ticket severity (CLAUDE.md §5, F3)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Channel(StrEnum):
    """Where a ticket came from (F1)."""

    EMAIL = "email"
    CHAT = "chat"
    WEB = "web"
    API = "api"


class Role(StrEnum):
    """RBAC roles, ordered by rank (CLAUDE.md §2; enforced by require_role)."""

    VIEWER = "viewer"
    AGENT = "agent"
    ADMIN = "admin"


class PlanTier(StrEnum):
    """Subscription plans (CLAUDE.md §5: free/pro/business/enterprise)."""

    FREE = "free"
    PRO = "pro"
    BUSINESS = "business"
    ENTERPRISE = "enterprise"


class MemoryNoteKind(StrEnum):
    """Long-term customer memory note kinds (CLAUDE.md §7.5)."""

    PREFERENCE = "preference"
    PAST_ISSUE = "past_issue"
    TROUBLESHOOTING = "troubleshooting"
    NOTE = "note"