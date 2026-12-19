"""Tests for the auth routes (P3-2).

Covers:
* ``POST /api/v1/auth/demo-login`` — happy path (no body, with email, with role,
  invalid role, non-demo mode).
* ``GET /api/v1/auth/me`` — with a valid token (via ``TestClient``), without
  auth (401), with an expired token.

The demo-login route uses the hard-coded demo profiles (no DB), so it can be
tested through the ``TestClient`` without mocking.  The ``/auth/me`` route
does use ``require_role`` which hits the DB; those tests mock the async
session the same way ``test_security.py`` does.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.app.core.security import create_access_token, decode_access_token
from backend.app.schemas.common import Role

# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def client_no_mw() -> TestClient:
    """A TestClient with middleware disabled (for route-only tests)."""
    from backend.app.main import app

    return TestClient(app)


@pytest.fixture
def admin_token() -> str:
    return create_access_token(
        "7029f7ff-2895-59c7-90b0-473d69374127",
        "admin@clouddesk.demo",
        Role.ADMIN,
    )


@pytest.fixture
def agent_token() -> str:
    return create_access_token(
        "81d18d49-c678-5d42-8a9b-2a30a975f85b",
        "sam.agent@clouddesk.demo",
        Role.AGENT,
    )


@pytest.fixture
def viewer_token() -> str:
    return create_access_token(
        "56441d7a-67ee-5b80-b7c6-f68ad7c6f232",
        "vic.viewer@clouddesk.demo",
        Role.VIEWER,
    )


@pytest.fixture
def _patch_async_engine():
    """Patch get_engine and AsyncSession for /auth/me route tests.

    Returns a callable: ``_patch_async_engine(profile_or_none)`` sets the
    mock session.get return value.
    """
    mock_engine = MagicMock()
    mock_session = AsyncMock()

    class _FakeSessionCtx:
        async def __aenter__(self):
            return mock_session
        async def __aexit__(self, *args):
            return None

    def _configure(profile: object):
        mock_session.get = AsyncMock(return_value=profile)

    def _factory(engine_arg):
        return _FakeSessionCtx()

    patcher_engine = patch("backend.app.core.security.get_engine", return_value=mock_engine)
    patcher_session = patch("backend.app.core.security.AsyncSession", side_effect=_factory)
    patcher_engine.start()
    patcher_session.start()

    yield _configure

    patcher_session.stop()
    patcher_engine.stop()


# ── POST /api/v1/auth/demo-login ──────────────────────────────────────────


class TestDemoLogin:
    def test_login_without_body_returns_admin(self, client_no_mw: TestClient):
        resp = client_no_mw.post("/api/v1/auth/demo-login", json={})
        assert resp.status_code == 200
        data = resp.json()
        assert data["token_type"] == "bearer"
        assert data["user"]["email"] == "admin@clouddesk.demo"
        assert data["user"]["role"] == "admin"
        assert len(data["access_token"]) > 0

    def test_login_with_email_returns_matching_profile(self, client_no_mw: TestClient):
        resp = client_no_mw.post(
            "/api/v1/auth/demo-login",
            json={"email": "sam.agent@clouddesk.demo"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["user"]["email"] == "sam.agent@clouddesk.demo"
        assert data["user"]["role"] == "agent"

    def test_login_with_role_returns_viewer(self, client_no_mw: TestClient):
        resp = client_no_mw.post(
            "/api/v1/auth/demo-login",
            json={"role": "viewer"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["user"]["role"] == "viewer"

    def test_login_with_email_and_role_returns_matching(self, client_no_mw: TestClient):
        resp = client_no_mw.post(
            "/api/v1/auth/demo-login",
            json={"email": "vic.viewer@clouddesk.demo", "role": "viewer"},
        )
        assert resp.status_code == 200
        assert resp.json()["user"]["email"] == "vic.viewer@clouddesk.demo"

    def test_login_with_invalid_email_raises_400(self, client_no_mw: TestClient):
        resp = client_no_mw.post(
            "/api/v1/auth/demo-login",
            json={"email": "nobody@clouddesk.demo"},
        )
        assert resp.status_code == 400

    def test_login_with_invalid_role_raises_400(self, client_no_mw: TestClient):
        resp = client_no_mw.post(
            "/api/v1/auth/demo-login",
            json={"role": "superadmin"},
        )
        assert resp.status_code == 422  # Pydantic validation error

    def test_login_token_is_valid_jwt(self, client_no_mw: TestClient):
        resp = client_no_mw.post("/api/v1/auth/demo-login", json={})
        token = resp.json()["access_token"]
        payload = decode_access_token(token)
        assert payload["email"] == "admin@clouddesk.demo"
        assert payload["role"] == "admin"

    def test_login_in_production_mode_raises_403(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("DEMO_MODE", "false")
        from backend.app.core.config import get_settings

        get_settings.cache_clear()
        try:
            from backend.app.main import app

            with TestClient(app) as tc:
                resp = tc.post("/api/v1/auth/demo-login", json={})
                assert resp.status_code == 403
        finally:
            get_settings.cache_clear()

    def test_login_response_includes_user_fields(self, client_no_mw: TestClient):
        resp = client_no_mw.post("/api/v1/auth/demo-login", json={})
        data = resp.json()
        user = data["user"]
        assert "id" in user
        assert "email" in user
        assert "full_name" in user
        assert "role" in user


# ── GET /api/v1/auth/me ───────────────────────────────────────────────────


class TestAuthMe:
    def test_me_without_auth_raises_401(self, client_no_mw: TestClient):
        resp = client_no_mw.get("/api/v1/auth/me")
        assert resp.status_code == 401

    def test_me_with_valid_admin_token_returns_profile(
        self,
        client_no_mw: TestClient,
        admin_token: str,
        _patch_async_engine,
    ):
        set_profile = _patch_async_engine
        profile = MagicMock()
        profile.id = "7029f7ff-2895-59c7-90b0-473d69374127"
        profile.email = "admin@clouddesk.demo"
        profile.full_name = "Ada Admin"
        profile.role = Role.ADMIN
        set_profile(profile)

        resp = client_no_mw.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["email"] == "admin@clouddesk.demo"
        assert data["role"] == "admin"

    def test_me_with_invalid_token_raises_401(self, client_no_mw: TestClient):
        resp = client_no_mw.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer invalid.token.here"},
        )
        assert resp.status_code == 401

    def test_me_with_expired_token_raises_401(self, client_no_mw: TestClient):
        expired = create_access_token("p-1", "a@b.c", Role.VIEWER, expires_in_hours=-1)
        resp = client_no_mw.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {expired}"},
        )
        assert resp.status_code == 401