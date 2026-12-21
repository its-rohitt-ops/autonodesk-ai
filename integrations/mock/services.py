"""In-memory mock adapters for the CloudDesk integrations (P6-4, F14).

These are the *only* adapters that exist in v1: CLAUDE.md §1 makes real
emails, real refunds and real workspace calls non-goals.  Each adapter keeps
its state in a plain dict and returns JSON-friendly results, so:

- the whole platform runs offline with no API key (F14);
- tests assert on recorded state instead of network calls;
- swapping in a real adapter (Phase 14+) changes ``factory.get_*`` and nothing
  else — the protocols in ``integrations.protocols`` are the contract.

Every method is ``async`` to match the protocols exactly; none of them sleeps.
"""

from __future__ import annotations

import uuid
from typing import Any


class MockEmailService:
    """Records sent emails in memory. Nothing leaves the process."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_reply(self, to: str, subject: str, body: str) -> dict[str, object]:
        message = {
            "message_id": f"msg-{uuid.uuid4().hex[:12]}",
            "to": to,
            "subject": subject,
            "body": body,
        }
        self.sent.append(message)
        return {"message_id": message["message_id"], "to": to, "accepted": True}


class MockChatService:
    """Records chat messages per channel in memory."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def send_message(self, channel: str, text: str) -> dict[str, object]:
        message = {
            "ts": f"{len(self.messages) + 1:04d}",
            "channel": channel,
            "text": text,
        }
        self.messages.append(message)
        return {"ts": message["ts"], "channel": channel, "accepted": True}


class MockBillingService:
    """Records refund requests. Money is never moved — not even in mock."""

    def __init__(self) -> None:
        self.refunds: dict[str, dict[str, Any]] = {}

    async def request_refund(
        self, customer_id: str, amount: float, reason: str
    ) -> dict[str, object]:
        refund_id = f"refund-{uuid.uuid4().hex[:12]}"
        self.refunds[refund_id] = {
            "refund_id": refund_id,
            "customer_id": customer_id,
            "amount": amount,
            "reason": reason,
            "status": "pending",
        }
        return {"refund_id": refund_id, "status": "pending"}

    async def confirm_refund(self, refund_id: str, approved: bool) -> dict[str, object]:
        refund = self.refunds.get(refund_id)
        if refund is None:
            raise LookupError(f"refund '{refund_id}' not found")
        refund["status"] = "approved" if approved else "rejected"
        return {"refund_id": refund_id, "status": refund["status"]}


class MockWorkspaceAdminService:
    """Records settings resets per workspace in memory."""

    def __init__(self) -> None:
        self.resets: list[dict[str, Any]] = []

    async def reset_settings(self, workspace_id: str) -> dict[str, object]:
        record = {"workspace_id": workspace_id, "reset": True}
        self.resets.append(record)
        return record


# ── Module-level default instances (used by the factory) ────────────────────

mock_email = MockEmailService()
mock_chat = MockChatService()
mock_billing = MockBillingService()
mock_workspace_admin = MockWorkspaceAdminService()