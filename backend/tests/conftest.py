"""Offline pytest harness — P1-3.

The whole suite must pass with **no network and no API key** (``make test``).
Two things stand between the suite and that guarantee, and this module fixes
both.  It is imported by pytest *before* any test module, so the environment is
already pinned by the time ``backend.app`` is imported.

1. **Ambient environment.**  ``Settings`` reads ``os.environ``.  A developer who
   exports ``DATABASE_URL``, ``LLM_PROVIDER`` or ``ENVIRONMENT`` for a manual
   run would otherwise change what ``Settings()`` returns inside unrelated
   tests.  :data:`OFFLINE_ENV` pins every variable the suite relies on to its
   documented default and **removes** the rest, so a test sees the same
   configuration on a laptop, in CI, and in a container.

2. **Cached settings.**  ``get_settings()`` is ``lru_cache``d and ``Settings``
   reads the environment at construction.  A test that changes the environment
   (``monkeypatch.setenv``) must not leak that change into the next test, so the
   cache is cleared before and after every test.

Nothing here performs I/O: no database, no Redis, no HTTP, no model call.  The
``offline_guard`` fixture additionally fails a test that tries to open a
network socket, so an accidental live call is a test failure rather than a
flaky network-dependent pass.
"""

from __future__ import annotations

import os
import socket
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

# Ensure the repository root is importable even when pytest is invoked from
# inside backend/ (pyproject sets pythonpath = ["."] relative to the rootdir).
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# ── Offline environment ───────────────────────────────────────────────────
# Every value here is the documented default from Settings / .env.example.
# They are *test-harness* values, not credentials: no secret is set, so a test
# can never accidentally exercise a real key.
OFFLINE_ENV: dict[str, str] = {
    "DEMO_MODE": "true",  # F14 — the offline demo
    "ENVIRONMENT": "development",
    "LOG_LEVEL": "INFO",
    "LOG_FORMAT": "json",  # the documented production default, as in dev
    "LLM_PROVIDER": "fake",  # F14 — no API key
    "EMBEDDING_PROVIDER": "fake",
    "VECTOR_STORE": "memory",
    "USE_FAKE_REDIS": "true",
    "LANGCHAIN_TRACING_V2": "false",
    "CORS_ORIGINS": "http://localhost:3000",
    "APPROVAL_REQUIRED_FOR_REFUNDS": "true",
    "MAX_REFUND_WITHOUT_APPROVAL": "0.0",
}

# SQLite databases are FILE-backed in every test (never ":memory:" — a new
# connection would be a new empty database).  The per-test paths are set by the
# offline_env fixture from tmp_path; these are the pre-import fallbacks so the
# environment is already sane before backend.app is first imported.
_TEST_TMP = Path(tempfile.gettempdir()) / "autonodesk-ai-pytest"
_TEST_TMP.mkdir(parents=True, exist_ok=True)
OFFLINE_ENV["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_TMP / 'bootstrap.db'}"
OFFLINE_ENV["CHECKPOINT_DB_PATH"] = str(_TEST_TMP / "checkpoints.db")

OFFLINE_ENV_KEYS: tuple[str, ...] = (
    "DEMO_MODE",
    "ENVIRONMENT",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LLM_PROVIDER",
    "EMBEDDING_PROVIDER",
    "VECTOR_STORE",
    "USE_FAKE_REDIS",
    "LANGCHAIN_TRACING_V2",
    "CORS_ORIGINS",
    "APPROVAL_REQUIRED_FOR_REFUNDS",
    "MAX_REFUND_WITHOUT_APPROVAL",
)

# Variables that must not survive into a test: a value exported by the shell for
# a manual run, or one that would point the suite at a real service.  They are
# removed rather than overwritten so a test that sets them still sees its own.
OFFLINE_ENV_REMOVED: tuple[str, ...] = (
    "JWT_SECRET",
    "SUPABASE_JWT_SECRET",
    "LLM_API_KEY",
    "LLM_MODEL",
    "EMBEDDING_MODEL",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "LANGCHAIN_API_KEY",
    "REDIS_URL",
    "QDRANT_URL",
    "QDRANT_API_KEY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
)


def _apply_offline_env(tmp_path: Path | None = None) -> None:
    """Pin ``os.environ`` to the offline baseline (idempotent).

    Without ``tmp_path`` the SQLite paths come from :data:`OFFLINE_ENV` and
    point at a shared scratch directory — used at import time, before pytest
    knows about ``tmp_path``.  With it, each test gets its own database file.
    """
    env = dict(OFFLINE_ENV)
    if tmp_path is not None:
        # Per-test file databases: no shared state between tests, and a
        # connection to the same file sees the data a previous write committed.
        env["DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
        env["CHECKPOINT_DB_PATH"] = str(tmp_path / "checkpoints.db")
    for key, value in env.items():
        os.environ[key] = value
    for key in OFFLINE_ENV_REMOVED:
        os.environ.pop(key, None)


# Pin the environment before any test module (and therefore any ``backend.app``
# import) reads it.
_apply_offline_env()


def _clear_settings_cache() -> None:
    """Drop the ``lru_cache`` on ``get_settings`` if the module is importable."""
    try:
        from backend.app.core.config import get_settings
    except ImportError:  # pragma: no cover — harness imported before the app
        return
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def no_dotenv_file() -> Iterator[None]:
    """Neutralise a developer's local ``.env`` file.

    ``Settings`` declares ``env_file=".env"``, and a value from that file
    outranks a variable the harness removed from ``os.environ``.  A ``.env`` on
    a developer's machine would therefore override the offline baseline, and a
    test could pick up a real provider key or a live ``DATABASE_URL`` — the
    harness removing the variable from ``os.environ`` is not enough.

    Setting ``env_file`` to ``None`` on the model config makes pydantic-settings
    read no file at all.  ``os.environ`` and explicit keyword arguments are
    unaffected, which is what every test relies on.
    """
    try:
        from backend.app.core.config import Settings
    except ImportError:  # pragma: no cover — harness imported before the app
        yield
        return

    original = Settings.model_config
    Settings.model_config = {**original, "env_file": None}
    try:
        yield
    finally:
        Settings.model_config = original
        _clear_settings_cache()


@pytest.fixture(autouse=True)
def offline_env(tmp_path: Path) -> Iterator[None]:
    """Re-pin the offline environment and reset cached settings around a test.

    Autouse, so every test gets it without asking.  The SQLite paths point at a
    per-test file under ``tmp_path`` — never ``:memory:``, where every new
    connection would be a new empty database — and are set **before** the app
    reads them.  ``monkeypatch`` reverts per-test env changes afterwards; this
    restores the harness baseline and drops ``get_settings()``'s cache so the
    next test constructs fresh.
    """
    _apply_offline_env(tmp_path)
    _clear_settings_cache()
    yield
    _apply_offline_env(tmp_path)
    _clear_settings_cache()


@pytest.fixture(autouse=True)
def offline_guard() -> Iterator[None]:
    """Fail a test that opens a network connection.

    ``make test`` must pass with no network.  A test that reaches for a real
    service should fail loudly here rather than pass by luck or hang on a
    timeout.  Loopback and Unix sockets stay allowed: the in-process ASGI test
    client does not open one, but a local test server would.
    """
    original = socket.socket.connect
    blocked: list[str] = []

    def guarded_connect(self: socket.socket, address: object) -> None:
        if _is_external(address):
            blocked.append(str(address))
            raise AssertionError(
                f"Test tried to open a network connection to {address!r}. "
                "The offline suite must not reach the network — use a fake "
                "provider or a mock."
            )
        return original(self, address)

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.socket.connect = original  # type: ignore[method-assign]


def _is_external(address: object) -> bool:
    """True when an address points outside this machine."""
    if isinstance(address, tuple) and len(address) >= 1:
        host = address[0]
        if isinstance(host, str):
            return host not in {"127.0.0.1", "::1", "localhost", ""}
    return False


@pytest.fixture
def app():
    """A fresh FastAPI application, built after the offline env is pinned."""
    from backend.app.main import app as fastapi_app

    return fastapi_app


@pytest.fixture
def client(app) -> Iterator[object]:
    """An in-process HTTP client for the FastAPI app (no network, no port)."""
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def settings_factory():
    """Build a ``Settings`` from keyword overrides under the harness baseline.

    Use this instead of ``Settings()`` when a test needs non-default values:
    the harness baseline still applies to everything the test does not override.
    """
    from backend.app.core.config import Settings

    def _make(**overrides: object) -> Settings:
        return Settings(**overrides)  # type: ignore[arg-type]

    return _make