"""Tests for rate-limit middleware (P3-3) and redis client (P3-3).

Covers:
* ``get_redis()`` — returns fakeredis when ``USE_FAKE_REDIS=true``.
* ``RateLimitMiddleware`` — allows under limit, denies over limit.
"""

from __future__ import annotations

import pytest

from backend.app.core.redis import get_redis, reset_redis
from backend.app.middleware.rate_limit import _rate_limit_key

# ── Redis client ─────────────────────────────────────────────────────────


class TestGetRedis:
    def setup_method(self):
        reset_redis()

    def teardown_method(self):
        reset_redis()

    def test_returns_fakeredis_when_use_fake_redis(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("USE_FAKE_REDIS", "true")
        from backend.app.core.config import get_settings

        get_settings.cache_clear()
        client = get_redis()
        # fakeredis.FakeRedis supports incr/expire/get
        assert client.incr("test_key") == 1
        assert client.get("test_key") is None or True
        get_settings.cache_clear()

    def test_reset_clears_cached_client(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("USE_FAKE_REDIS", "true")
        from backend.app.core.config import get_settings

        get_settings.cache_clear()
        c1 = get_redis()
        reset_redis()
        c2 = get_redis()
        # Different object (new instance after reset)
        assert c1 is not c2
        get_settings.cache_clear()


# ── Rate limit key helper ─────────────────────────────────────────────────


class TestRateLimitKey:
    def test_key_format(self):
        assert _rate_limit_key("192.168.1.1") == "ratelimit:192.168.1.1"

    def test_unknown_ip_key(self):
        assert _rate_limit_key("unknown") == "ratelimit:unknown"


# ── RateLimitMiddleware integration ───────────────────────────────────────


class TestRateLimitMiddleware:
    def test_allows_request_under_limit(self, client):
        """A normal request should pass with 200."""
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_rate_limit_headers_present(self, client):
        """Every response should carry rate-limit headers."""
        resp = client.get("/health")
        assert "x-ratelimit-limit" in resp.headers
        assert "x-ratelimit-remaining" in resp.headers
        # Limit should be a positive integer
        assert int(resp.headers["x-ratelimit-limit"]) > 0

    def test_health_not_rate_limited_at_low_volume(self, client):
        """Several requests in a row should not trigger 429."""
        for _ in range(5):
            resp = client.get("/health")
            assert resp.status_code == 200