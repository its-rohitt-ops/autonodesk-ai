"""Mock integration adapter tests — Phase 6 (P6-4).

Every mock is in-memory: the tests assert on recorded state, never on a
network call (the ``offline_guard`` fixture would fail the test anyway).
"""

from __future__ import annotations

import pytest

from integrations.factory import (
    get_billing_service,
    get_chat_service,
    get_email_service,
    get_workspace_admin_service,
)
from integrations.mock.services import (
    MockBillingService,
    MockChatService,
    MockEmailService,
    MockWorkspaceAdminService,
)
from integrations.protocols import (
    BillingService,
    ChatService,
    EmailService,
    WorkspaceAdminService,
)


class TestFactory:
    def test_factory_returns_protocol_conform_mocks(self) -> None:
        assert isinstance(get_email_service(), EmailService)
        assert isinstance(get_chat_service(), ChatService)
        assert isinstance(get_billing_service(), BillingService)
        assert isinstance(get_workspace_admin_service(), WorkspaceAdminService)

    def test_factory_is_stable(self) -> None:
        assert get_email_service() is get_email_service()


class TestMockEmailService:
    async def test_send_reply_records(self) -> None:
        service = MockEmailService()
        result = await service.send_reply("ops@acme.example", "Re: refund", "we are on it")
        assert result["accepted"] is True
        assert len(service.sent) == 1
        assert service.sent[0]["to"] == "ops@acme.example"


class TestMockChatService:
    async def test_send_message_records(self) -> None:
        service = MockChatService()
        result = await service.send_message("#support", "ticket CD-1002 escalated")
        assert result["accepted"] is True
        assert service.messages[0]["channel"] == "#support"


class TestMockBillingService:
    async def test_request_refund_is_pending(self) -> None:
        service = MockBillingService()
        result = await service.request_refund("cust-1", 30.0, "overcharge")
        assert result["status"] == "pending"
        assert service.refunds[result["refund_id"]]["amount"] == 30.0

    async def test_confirm_refund_applies_decision(self) -> None:
        service = MockBillingService()
        filed = await service.request_refund("cust-1", 30.0, "overcharge")
        approved = await service.confirm_refund(filed["refund_id"], True)
        assert approved["status"] == "approved"
        rejected = await service.confirm_refund(filed["refund_id"], False)
        assert rejected["status"] == "rejected"

    async def test_confirm_unknown_refund_raises(self) -> None:
        service = MockBillingService()
        with pytest.raises(LookupError):
            await service.confirm_refund("nope", True)


class TestMockWorkspaceAdminService:
    async def test_reset_settings_records(self) -> None:
        service = MockWorkspaceAdminService()
        result = await service.reset_settings("ws-1")
        assert result == {"workspace_id": "ws-1", "reset": True}
        assert len(service.resets) == 1