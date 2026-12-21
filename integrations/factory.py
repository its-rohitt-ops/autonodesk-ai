"""Factory for integration adapters — the single place that picks an adapter (P6-4).

v1 ships mocks only (CLAUDE.md §1): every getter returns the in-memory mock
from ``integrations.mock.services``.  The seam is deliberate — when a real
adapter exists (Phase 14+), only this module changes; callers depend on the
protocols in ``integrations.protocols``.
"""

from __future__ import annotations

from integrations.mock.services import (
    mock_billing,
    mock_chat,
    mock_email,
    mock_workspace_admin,
)
from integrations.protocols import (
    BillingService,
    ChatService,
    EmailService,
    WorkspaceAdminService,
)


def get_email_service() -> EmailService:
    """The email adapter (mock in v1)."""
    return mock_email


def get_chat_service() -> ChatService:
    """The chat adapter (mock in v1)."""
    return mock_chat


def get_billing_service() -> BillingService:
    """The billing adapter (mock in v1 — records requests, never moves money)."""
    return mock_billing


def get_workspace_admin_service() -> WorkspaceAdminService:
    """The workspace-admin adapter (mock in v1)."""
    return mock_workspace_admin