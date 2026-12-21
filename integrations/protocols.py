"""Protocols for external CloudDesk services (CLAUDE.md §4.2, P6-4).

Each external system the platform would talk to in production — email, chat,
billing, workspace admin — is described here as a ``typing.Protocol``: the
*shape* code depends on, not a concrete client.  The demo/mock adapters in
``integrations.mock.services`` implement these protocols; a real adapter would
implement the same shape, and nothing above this layer changes.

Layer rule: ``integrations/`` is never imported by ``core/``, and the tools
(P6-2/P6-3) talk to these protocols rather than to any concrete adapter.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class EmailService(Protocol):
    """Outbound email (ticket replies, notifications)."""

    async def send_reply(self, to: str, subject: str, body: str) -> dict[str, object]:
        """Send one email. Returns {message_id, to, accepted}."""
        ...


@runtime_checkable
class ChatService(Protocol):
    """Chat-messaging integrations (e.g. Slack notifications)."""

    async def send_message(self, channel: str, text: str) -> dict[str, object]:
        """Post one message to a channel. Returns {ts, channel, accepted}."""
        ...


@runtime_checkable
class BillingService(Protocol):
    """Refund execution against the billing system.

    The mock never moves money: ``request_refund`` records a refund request
    and returns an id a human approval (Phase 11) later confirms.
    """

    async def request_refund(
        self, customer_id: str, amount: float, reason: str
    ) -> dict[str, object]:
        """File a refund request. Returns {refund_id, status: 'pending'|"approved"}."""
        ...

    async def confirm_refund(self, refund_id: str, approved: bool) -> dict[str, object]:
        """Apply a human decision to a filed request. Returns {refund_id, status}."""
        ...


@runtime_checkable
class WorkspaceAdminService(Protocol):
    """Workspace administration (settings resets, quota adjustments)."""

    async def reset_settings(self, workspace_id: str) -> dict[str, object]:
        """Reset workspace settings to defaults. Returns {workspace_id, reset}."""
        ...