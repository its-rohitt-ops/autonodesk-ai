"""Tests for JWT creation, verification, demo tokens, and role guard (P3-1).

Covers:
* :func:`create_access_token` and :func:`decode_access_token` round-trip.
* Expired, tampered and malformed tokens.
* :func:`create_demo_token_for_email` — happy path, missing profile, production
  guard (sync engine mocked).
* :class:`require_role` dependency.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException, Request, status

from backend.app.core.security import (
    create_access_token,
    create_demo_token_for_email,
    decode_access_token,
    require_role,
)
from backend.app.schemas.common import Role

# ── Fixtures ─────────────────────────────────────────────────────────────────


# ── Token round-trip ────────────────────────────────────────────────────────


class TestTokenRoundTrip:
    """Create a token and decode it back — no mock needed (pure function)."""

    def test_create_and_decode_returns_payload(self):
        token = create_access_token("p-1", "admin@clouddesk.demo", Role.ADMIN)
        payload = decode_access_token(token)
        assert payload["sub"] == "p-1"
        assert payload["email"] == "admin@clouddesk.demo"
        assert payload["role"] == "admin"
        assert "iat" in payload
        assert "exp" in payload

    def test_create_with_agent_role(self):
        token = create_access_token("p-2", "sam@example.com", Role.AGENT)
        payload = decode_access_token(token)
        assert payload["role"] == "agent"

    def test_create_with_viewer_role(self):
        token = create_access_token("p-3", "vic@example.com", Role.VIEWER)
        payload = decode_access_token(token)
        assert payload["role"] == "viewer"

    def test_token_uses_hs256_algorithm(self):
        token = create_access_token("p-1", "a@b.c", Role.VIEWER)
        header = jwt.get_unverified_header(token)
        assert header["alg"] == "HS256"


# ── Verification / error cases ──────────────────────────────────────────────


class TestDecodeErrors:
    def test_expired_token_raises(self):
        token = create_access_token("p-1", "a@b.c", Role.VIEWER, expires_in_hours=-1)
        with pytest.raises(jwt.ExpiredSignatureError):
            decode_access_token(token)

    def test_wrong_secret_raises(self):
        wrong = jwt.encode(
            {"sub": "p-1", "email": "a@b.c", "role": "viewer",
             "iat": datetime.now(UTC), "exp": datetime.now(UTC)},
            "wrong-secret-32-bytes-long-ok-xx",
            algorithm="HS256",
        )
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token(wrong)

    def test_malformed_token_raises(self):
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token("not.a.token")

    def test_empty_token_raises(self):
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token("")

    def test_tampered_token_raises(self):
        token = create_access_token("p-1", "a@b.c", Role.VIEWER)
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token(token[:-5] + "XXXXX")


# ── Demo token helper (sync DB engine) ──────────────────────────────────────


@pytest.fixture(autouse=True)
def _patch_sync_engine():
    """Patch ``get_engine().sync_engine`` so ``create_demo_token_for_email`` can
    run without a real database.  The ``Session`` that uses that engine is
    returned as a MagicMock whose ``scalar`` method we control per test."""
    patcher = patch("backend.app.core.security.Session")
    mock_session_cls = patcher.start()
    mock_session_instance = MagicMock()
    # sync_engine().Session(...) -> mock_session_instance
    mock_session_cls.return_value.__enter__.return_value = mock_session_instance
    mock_session_cls.return_value.__exit__.return_value = None
    yield mock_session_instance
    patcher.stop()


def _profile_row(email: str, role: str, profile_id: str) -> MagicMock:
    p = MagicMock()
    p.id = profile_id
    p.email = email
    p.full_name = "Test User"
    p.role = Role(role)
    return p


class TestCreateDemoTokenForEmail:
    def test_returns_token_for_admin(self, _patch_sync_engine):
        _patch_sync_engine.scalar.return_value = _profile_row(
            "admin@clouddesk.demo", "admin", "7029f7ff-2895-59c7-90b0-473d69374127"
        )
        result = create_demo_token_for_email("admin@clouddesk.demo")
        assert result["token_type"] == "bearer"
        assert result["user"]["email"] == "admin@clouddesk.demo"
        assert result["user"]["role"] == "admin"
        payload = decode_access_token(result["access_token"])
        assert payload["email"] == "admin@clouddesk.demo"

    def test_returns_token_for_agent(self, _patch_sync_engine):
        _patch_sync_engine.scalar.return_value = _profile_row(
            "sam.agent@clouddesk.demo", "agent", "81d18d49-c678-5d42-8a9b-2a30a975f85b"
        )
        result = create_demo_token_for_email("sam.agent@clouddesk.demo")
        assert result["user"]["role"] == "agent"

    def test_returns_token_for_viewer(self, _patch_sync_engine):
        _patch_sync_engine.scalar.return_value = _profile_row(
            "vic.viewer@clouddesk.demo", "viewer", "56441d7a-67ee-5b80-b7c6-f68ad7c6f232"
        )
        result = create_demo_token_for_email("vic.viewer@clouddesk.demo")
        assert result["user"]["role"] == "viewer"

    def test_unknown_email_raises(self, _patch_sync_engine):
        _patch_sync_engine.scalar.return_value = None
        with pytest.raises(ValueError, match="No profile found"):
            create_demo_token_for_email("nobody@clouddesk.demo")

    def test_production_mode_raises(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("DEMO_MODE", "false")
        from backend.app.core.config import get_settings

        get_settings.cache_clear()
        try:
            with pytest.raises(PermissionError, match="only available in DEMO_MODE"):
                create_demo_token_for_email("admin@clouddesk.demo")
        finally:
            get_settings.cache_clear()


# ── require_role dependency ──────────────────────────────────────────────────


def _mock_request(headers: dict[str, str] | None = None) -> Request:
    req = MagicMock(spec=Request)
    req.headers = headers or {}
    return req


@pytest.fixture
def _patch_async_engine():
    """Patch ``get_engine`` and ``AsyncSession`` so the ``require_role``
    dependency does not talk to a real database.

    ``require_role.__call__`` does:
        ``async with AsyncSession(engine) as session:``
        ``    profile = await session.get(Profile, profile_id)``

    We patch ``AsyncSession`` so that calling it returns a context-manager
    whose ``__aenter__`` returns the mock session, and whose ``session.get``
    is an ``AsyncMock`` we control per test.

    The fixture returns a callable: ``_patch_async_engine(profile_or_none)``
    sets the mock ``session.get`` return value.
    """
    mock_engine = MagicMock()

    # Create an async context manager class that wraps our mock session.
    mock_session = AsyncMock()

    @asynccontextmanager
    async def _fake_session_cm(engine_arg):
        yield mock_session

    # AsyncSession(engine_arg) -> a context manager whose __aenter__ yields mock_session.
    # But `async with AsyncSession(engine) as session:` calls
    # `AsyncSession(engine).__aenter__()`.  So we make AsyncSession callable
    # and return an object with __aenter__/__aexit__.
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


class TestRequireRole:
    ADMIN_ID = "7029f7ff-2895-59c7-90b0-473d69374127"
    VIEWER_ID = "56441d7a-67ee-5b80-b7c6-f68ad7c6f232"

    @staticmethod
    def _profile(id: str, role: Role, active: bool = True) -> MagicMock:
        p = MagicMock()
        p.id = id
        p.email = "user@clouddesk.demo"
        p.full_name = "Test"
        p.role = role
        p.is_active = active
        return p

    async def test_returns_profile_for_valid_token(self, _patch_async_engine):
        set_profile = _patch_async_engine
        set_profile(self._profile(self.ADMIN_ID, Role.ADMIN))

        token = create_access_token(self.ADMIN_ID, "admin@clouddesk.demo", Role.ADMIN)
        req = _mock_request({"Authorization": f"Bearer {token}"})

        dep = require_role(Role.VIEWER)
        result = await dep(req)
        assert result.id == self.ADMIN_ID
        assert result.role == Role.ADMIN

    async def test_viewer_cannot_access_agent_route(self, _patch_async_engine):
        set_profile = _patch_async_engine
        set_profile(self._profile(self.VIEWER_ID, Role.VIEWER))

        token = create_access_token(self.VIEWER_ID, "vic@clouddesk.demo", Role.VIEWER)
        req = _mock_request({"Authorization": f"Bearer {token}"})

        dep = require_role(Role.AGENT)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_403_FORBIDDEN

    async def test_admin_can_access_viewer_route(self, _patch_async_engine):
        set_profile = _patch_async_engine
        set_profile(self._profile(self.ADMIN_ID, Role.ADMIN))

        token = create_access_token(self.ADMIN_ID, "admin@clouddesk.demo", Role.ADMIN)
        req = _mock_request({"Authorization": f"Bearer {token}"})

        dep = require_role(Role.VIEWER)
        result = await dep(req)
        assert result is not None

    async def test_admin_can_access_agent_route(self, _patch_async_engine):
        set_profile = _patch_async_engine
        set_profile(self._profile(self.ADMIN_ID, Role.ADMIN))

        token = create_access_token(self.ADMIN_ID, "admin@clouddesk.demo", Role.ADMIN)
        req = _mock_request({"Authorization": f"Bearer {token}"})

        dep = require_role(Role.AGENT)
        result = await dep(req)
        assert result is not None

    async def test_missing_header_raises_401(self):
        req = _mock_request({})
        dep = require_role(Role.VIEWER)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_malformed_auth_header_raises_401(self):
        req = _mock_request({"Authorization": "NotBearer xyz"})
        dep = require_role(Role.VIEWER)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_expired_token_raises_401(self):
        expired = create_access_token(self.ADMIN_ID, "a@b.c", Role.ADMIN, expires_in_hours=-1)
        req = _mock_request({"Authorization": f"Bearer {expired}"})
        dep = require_role(Role.VIEWER)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED
        assert "expired" in exc.value.detail.lower()

    async def test_invalid_token_raises_401(self):
        req = _mock_request({"Authorization": "Bearer definitely.not.a.jwt"})
        dep = require_role(Role.VIEWER)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_inactive_profile_raises_401(self, _patch_async_engine):
        set_profile = _patch_async_engine
        set_profile(self._profile(self.ADMIN_ID, Role.ADMIN, active=False))

        token = create_access_token(self.ADMIN_ID, "a@b.c", Role.ADMIN)
        req = _mock_request({"Authorization": f"Bearer {token}"})

        dep = require_role(Role.VIEWER)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED

    async def test_missing_profile_raises_401(self, _patch_async_engine):
        set_profile = _patch_async_engine
        set_profile(None)

        token = create_access_token("nonexistent", "noone@example.com", Role.VIEWER)
        req = _mock_request({"Authorization": f"Bearer {token}"})

        dep = require_role(Role.VIEWER)
        with pytest.raises(HTTPException) as exc:
            await dep(req)
        assert exc.value.status_code == status.HTTP_401_UNAUTHORIZED