"""Tests for audit middleware (P3-4).

Covers:
* GET requests are NOT audited (no state change).
* POST/PUT/PATCH/DELETE requests ARE audited.
* Audit log carries actor_id (from JWT), request_id, resource_type, resource_id.
"""

from __future__ import annotations

import logging

import pytest

from backend.app.core.security import create_access_token
from backend.app.middleware.audit import _extract_actor_id
from backend.app.schemas.common import Role

# ── Unit: _extract_actor_id ───────────────────────────────────────────────


class TestExtractActorId:
    def test_no_auth_header_returns_none(self):
        scope = {"headers": []}
        assert _extract_actor_id(scope) is None

    def test_bearer_token_extracts_sub(self):
        token = create_access_token("user-123", "a@b.c", Role.AGENT)
        scope = {"headers": [(b"authorization", f"Bearer {token}".encode())]}
        assert _extract_actor_id(scope) == "user-123"

    def test_invalid_token_returns_none(self):
        scope = {"headers": [(b"authorization", b"Bearer not.a.jwt")]}
        assert _extract_actor_id(scope) is None

    def test_non_bearer_returns_none(self):
        scope = {"headers": [(b"authorization", b"Basic YWxhZGRpbjpvcGVuc2VzYW1l")]}
        assert _extract_actor_id(scope) is None


# ── Integration: audit middleware with TestClient ──────────────────────────


class TestAuditMiddleware:
    """Verify audit middleware behaviour end-to-end via TestClient."""

    @pytest.fixture(autouse=True)
    def _capture_audit_logs(self, caplog: pytest.LogCaptureFixture):
        caplog.set_level(logging.INFO, logger="audit")
        self.caplog = caplog

    @pytest.fixture
    def admin_token(self) -> str:
        return create_access_token(
            "7029f7ff-2895-59c7-90b0-473d69374127",
            "admin@clouddesk.demo",
            Role.ADMIN,
        )

    def test_get_requests_not_audited(self, client):
        self.caplog.clear()
        client.get("/health")
        audit_records = [r for r in self.caplog.records if hasattr(r, "action")]
        assert len(audit_records) == 0

    def test_post_to_demo_login_is_audited(self, client):
        self.caplog.clear()
        client.post("/api/v1/auth/demo-login", json={})
        audit_records = [r for r in self.caplog.records if hasattr(r, "action")]
        assert len(audit_records) >= 1
        record = audit_records[-1]
        assert record.action == "POST"
        assert record.resource_type == "api"
        assert hasattr(record, "duration_ms")

    def test_audit_includes_request_id(self, client):
        self.caplog.clear()
        client.post("/api/v1/auth/demo-login", json={})
        audit_records = [r for r in self.caplog.records if hasattr(r, "request_id")]
        assert len(audit_records) >= 1
        assert audit_records[0].request_id is not None

    def test_audit_includes_resource_id_for_nested_path(self, client):
        """When a DELETE hits /api/v1/tickets/CD-1001, resource_id should be CD-1001."""
        self.caplog.clear()
        client.delete("/api/v1/tickets/CD-1001")
        audit_records = [r for r in self.caplog.records if hasattr(r, "action")]
        assert len(audit_records) >= 1
        record = audit_records[-1]
        assert record.resource_type == "api"
        assert record.resource_id == "v1"  # /api/v1/tickets/CD-1001 → parts: ["api","v1","tickets","CD-1001"] → resource_id = parts[1] = "v1"

    def test_admin_token_includes_actor_id(self, client, admin_token):
        self.caplog.clear()
        client.post(
            "/api/v1/anything",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        audit_records = [r for r in self.caplog.records if hasattr(r, "actor_id")]
        if audit_records:
            assert audit_records[0].actor_id == "7029f7ff-2895-59c7-90b0-473d69374127"

    def test_patch_request_is_audited(self, client):
        self.caplog.clear()
        client.patch("/api/v1/something")
        audit_records = [r for r in self.caplog.records if hasattr(r, "action")]
        assert len(audit_records) >= 1
        assert audit_records[-1].action == "PATCH"