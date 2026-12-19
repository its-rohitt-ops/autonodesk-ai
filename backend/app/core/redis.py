"""Redis client factory — lazy singleton with fakeredis fallback (P3-3).

``get_redis()`` returns a Redis client:

* If ``USE_FAKE_REDIS=true`` or ``redis`` is not installed, returns a
  ``fakeredis.FakeRedis`` instance (in-process, no network).
* Otherwise, connects to ``REDIS_URL`` with a real ``redis.Redis`` client.

The client is lazily created on first call and cached for the process lifetime.
"""

from __future__ import annotations

import logging

from backend.app.core.config import get_settings

logger = logging.getLogger(__name__)

_client: object | None = None


def get_redis() -> object:
    """Return a Redis client (real or fake), creating it on first call.

    Returns:
        A Redis-compatible client object (``redis.Redis`` or
        ``fakeredis.FakeRedis``).

    Raises:
        RuntimeError: If a real Redis client is requested but the ``redis``
            package is not installed and ``USE_FAKE_REDIS`` is false.
    """
    global _client
    if _client is not None:
        return _client

    settings = get_settings()

    # Decide: fake or real?
    use_fake = settings.USE_FAKE_REDIS or not settings.REDIS_URL

    if use_fake:
        try:
            import fakeredis

            _client = fakeredis.FakeRedis(decode_responses=True)
            logger.debug("Using fakeredis (in-process)")
        except ImportError:
            msg = (
                "fakeredis is not installed.  Install it with: "
                "uv add --dev fakeredis  (or set USE_FAKE_REDIS=false "
                "and provide a real REDIS_URL)"
            )
            raise RuntimeError(msg) from None
    else:
        try:
            import redis as redis_lib

            _client = redis_lib.Redis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
            )
            logger.debug("Connected to Redis at %s", settings.REDIS_URL)
        except ImportError:
            msg = (
                "redis is not installed.  Install it with:  uv add redis  "
                "(or set USE_FAKE_REDIS=true to use the in-process fake)"
            )
            raise RuntimeError(msg) from None

    return _client


def reset_redis() -> None:
    """Reset the cached client (for testing)."""
    global _client
    _client = None


__all__ = ["get_redis", "reset_redis"]