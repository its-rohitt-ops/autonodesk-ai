"""Rate-limit middleware (N2) — sliding-window per IP using Redis (P3-3).

The middleware reads ``RATE_LIMIT_PER_MINUTE`` from settings and uses a Redis
(real or fakeredis) counter with a TTL-based sliding window.  When the client
exceeds the limit, the middleware returns a **429 Too Many Requests** with a
``Retry-After`` header.

The middleware is placed **after** ``RequestIdMiddleware`` in the stack so
every rate-limited response includes ``X-Request-ID``.

Configuration:
* ``RATE_LIMIT_PER_MINUTE`` (env) — default 120.
* ``REDIS_URL`` (env) — Redis connection string.  In demo mode a fakeredis
  instance is used automatically (see ``core.redis``).
"""

from __future__ import annotations

import time

from starlette.datastructures import MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from backend.app.core.config import get_settings
from backend.app.core.redis import get_redis

RETRY_AFTER_SECONDS = 60


class RateLimitMiddleware:
    """ASGI middleware that enforces a per-IP rate limit."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # ── Extract client IP ────────────────────────────────────────────
        client = scope.get("client")
        client_ip = client[0] if client else "unknown"

        # ── Check limit ──────────────────────────────────────────────────
        settings = get_settings()
        limit = settings.RATE_LIMIT_PER_MINUTE

        is_allowed, remaining = await _check_rate(client_ip, limit)

        if not is_allowed:
            resp = PlainTextResponse(
                status_code=429,
                content=f"Rate limit exceeded. Try again in {RETRY_AFTER_SECONDS} seconds.",
                headers={
                    "Retry-After": str(RETRY_AFTER_SECONDS),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
            await resp(scope, receive, send)
            return

        # ── Forward request, injecting rate-limit response headers ───────
        async def send_with_headers(message: dict) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-RateLimit-Limit"] = str(limit)
                headers["X-RateLimit-Remaining"] = str(remaining)
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _rate_limit_key(client_ip: str) -> str:
    """Return the Redis key for a given client IP."""
    return f"ratelimit:{client_ip}"


async def _check_rate(client_ip: str, limit: int) -> tuple[bool, int]:
    """Increment the rate-limit counter and return ``(allowed, remaining)``.

    Uses a TTL-based sliding window approach: the key expires after 60 seconds,
    and ``INCR`` creates it with TTL 1.  If the current count exceeds ``limit``,
    the request is denied.
    """
    redis_client = get_redis()
    key = _rate_limit_key(client_ip)

    now = int(time.time())
    window_key = f"{key}:{now // 60}"

    # INCR creates or increments; EXPIRE sets 120s TTL so the key cleans up
    # after two windows.
    count = redis_client.incr(window_key)  # type: ignore[no-untyped-call]
    redis_client.expire(window_key, 120)  # type: ignore[no-untyped-call]

    remaining = max(0, limit - count)
    allowed = count <= limit
    return allowed, remaining


__all__ = ["RateLimitMiddleware"]