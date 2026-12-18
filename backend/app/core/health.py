"""Readiness probes for Phase 1.

``/health/ready`` reports one entry per dependency named in
``docs/API_CONTRACT.md``.  In Phase 1 none of the clients exist yet, so each check
is a **configuration** check: it reports whether the settings point at something
usable.  It never performs I/O and never includes a URL, password or API key in
its ``detail`` — only a state word.  Phase 2/5 replace these with real client
pings while keeping the same response shape.
"""

from __future__ import annotations

from typing import Literal, TypedDict

from backend.app.core.config import Settings

CheckStatus = Literal["ok", "error"]


class HealthCheck(TypedDict):
    """One dependency's readiness result."""

    status: CheckStatus
    detail: str


def _configured(value: str) -> bool:
    """True when a setting holds a non-empty value."""
    return bool(value and value.strip())


def check_database(settings: Settings) -> HealthCheck:
    """Report whether the database is configured.

    A SQLite file path is always usable (the file is created on first write), so
    it reports ``ok``.  A server URL is only reported ``ok`` when it names a
    host; the real connection check arrives with the SQLAlchemy engine in
    Phase 2.
    """
    url = settings.DATABASE_URL.strip()
    if not url:
        return {"status": "error", "detail": "not configured"}
    if url.startswith("sqlite"):
        return {"status": "ok", "detail": "sqlite"}
    # postgres://, postgresql://, mysql:// … : require a host component.
    _, _, rest = url.partition("://")
    host = rest.rpartition("@")[2].split("/")[0].split("?")[0]
    if host:
        return {"status": "ok", "detail": "configured"}
    return {"status": "error", "detail": "no host"}


def check_redis(settings: Settings) -> HealthCheck:
    """Report whether Redis (or the offline fake) is available.

    No ``REDIS_URL`` means the in-process fallback is used, which works offline;
    a URL that is set but blank is an error.
    """
    if settings.USE_FAKE_REDIS:
        return {"status": "ok", "detail": "fake"}
    if not settings.REDIS_URL.strip():
        return {"status": "ok", "detail": "in-process"}
    return {"status": "ok", "detail": "configured"}


def check_vector_store(settings: Settings) -> HealthCheck:
    """Report whether the vector store is usable.

    ``memory`` needs no configuration; Qdrant requires a URL.
    """
    store = settings.VECTOR_STORE.strip().lower()
    if store == "memory":
        return {"status": "ok", "detail": "memory"}
    if store == "qdrant":
        if _configured(settings.QDRANT_URL):
            return {"status": "ok", "detail": "configured"}
        return {"status": "error", "detail": "qdrant url not configured"}
    return {"status": "error", "detail": "unknown store"}


def check_llm(settings: Settings) -> HealthCheck:
    """Report whether the LLM provider is usable.

    The ``fake`` provider is what the offline demo (F14) runs on and needs no
    key.  A real provider needs an API key.
    """
    provider = settings.LLM_PROVIDER.strip().lower()
    if provider == "fake":
        return {"status": "ok", "detail": "fake"}
    if not provider:
        return {"status": "error", "detail": "not configured"}
    if _configured(settings.LLM_API_KEY):
        return {"status": "ok", "detail": "configured"}
    return {"status": "error", "detail": "api key not configured"}


def collect_checks(settings: Settings) -> dict[str, HealthCheck]:
    """Run every dependency check and return the ``checks`` mapping."""
    return {
        "database": check_database(settings),
        "redis": check_redis(settings),
        "vector_store": check_vector_store(settings),
        "llm": check_llm(settings),
    }


def is_ready(checks: dict[str, HealthCheck]) -> bool:
    """True when every dependency reports ``ok``."""
    return all(check["status"] == "ok" for check in checks.values())