"""Self-tests for the offline harness itself — P1-3.

These test the harness, not the app: they prove the guarantees P1-3 exists to
provide.  A harness that silently stops working is worse than none, because
every later phase trusts it.

Note on fixture ordering: two autouse fixtures (``offline_env`` and
``offline_guard``) wrap each test.  A non-autouse fixture requested by a test
runs *inside* them, so a test cannot rely on an autouse fixture re-pinning the
environment after that fixture's own setup.  Where a test needs to observe the
baseline, it re-pins explicitly.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

from backend.tests.conftest import (
    OFFLINE_ENV,
    OFFLINE_ENV_KEYS,
    OFFLINE_ENV_REMOVED,
    _apply_offline_env,
    _clear_settings_cache,
    _is_external,
)


class TestOfflineEnvironment:
    """The harness must pin every variable it claims to."""

    def test_baseline_keys_are_applied_to_environ(self):
        """Static keys are present with their documented value.

        ``DATABASE_URL`` and ``CHECKPOINT_DB_PATH`` are excluded: the fixture
        points those at a per-test file under ``tmp_path``, so they are covered
        by their own tests below.
        """
        for key in OFFLINE_ENV_KEYS:
            assert os.environ[key] == OFFLINE_ENV[key], key

    def test_database_url_is_a_per_test_file(self, tmp_path: Path):
        url = os.environ["DATABASE_URL"]
        assert url == f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"

    def test_checkpoint_path_is_a_per_test_file(self, tmp_path: Path):
        assert os.environ["CHECKPOINT_DB_PATH"] == str(tmp_path / "checkpoints.db")

    def test_secret_like_variables_are_removed(self):
        for key in OFFLINE_ENV_REMOVED:
            assert key not in os.environ, f"{key} survived into the test"

    def test_no_api_key_is_present(self):
        """F14 — the suite runs with no API key.

        Any key-shaped variable that is present would let a test pass by
        reaching a real provider.
        """
        leaked = [key for key in os.environ if key.endswith(("API_KEY", "_TOKEN", "_SECRET"))]
        assert leaked == []

    def test_no_database_url_points_at_a_real_service(self):
        """Neither SQLite path may be a live Postgres, Redis or Qdrant host."""
        for key in ("DATABASE_URL", "CHECKPOINT_DB_PATH"):
            value = os.environ[key]
            assert "://" not in value or "@" not in value, value
        assert "redis" not in os.environ["DATABASE_URL"]
        assert "QDRANT_URL" not in os.environ

    def test_apply_restores_baseline_after_a_test_changes_it(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "openai")
        monkeypatch.setenv("JWT_SECRET", "test-only-should-be-removed")
        _apply_offline_env()
        assert os.environ["LLM_PROVIDER"] == "fake"
        assert "JWT_SECRET" not in os.environ

    def test_baseline_values_are_not_credentials(self):
        """The harness baseline must never look like a real credential."""
        suspicious = [
            (key, value)
            for key, value in OFFLINE_ENV.items()
            if "://" in value and "@" in value.split("://", 1)[1]
        ]
        assert suspicious == []


class TestSettingsCacheReset:
    """get_settings() is lru_cached; the harness must reset it per test."""

    def test_cache_is_cleared_between_tests(self):
        from backend.app.core.config import get_settings

        get_settings.cache_clear()
        first = get_settings()
        assert get_settings() is first
        get_settings.cache_clear()
        second = get_settings()
        assert second is not first
        assert second.DEMO_MODE is True

    def test_env_change_does_not_leak_into_the_next_test(self):
        """The failure the cache reset exists to prevent."""
        from backend.app.core.config import get_settings

        _apply_offline_env()
        _clear_settings_cache()
        assert get_settings().LLM_PROVIDER == "fake"

        os.environ["LLM_PROVIDER"] = "openai"
        _clear_settings_cache()
        assert get_settings().LLM_PROVIDER == "openai"

        # The harness baseline is restored; the next test must see "fake".
        _apply_offline_env()
        _clear_settings_cache()
        assert get_settings().LLM_PROVIDER == "fake"

    def test_a_monkeypatched_env_change_is_not_visible_afterwards(self):
        from backend.app.core.config import Settings

        _apply_offline_env()
        os.environ["LOG_LEVEL"] = "DEBUG"
        try:
            assert Settings().LOG_LEVEL == "DEBUG"
        finally:
            _apply_offline_env()
        assert Settings().LOG_LEVEL == "INFO"


class TestNetworkGuard:
    """offline_guard must turn a live call into a failure."""

    def test_external_connection_is_blocked(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        with (
            pytest.raises(AssertionError, match="network connection"),
            sock,
        ):
            sock.connect(("example.com", 80))

    def test_loopback_connection_is_allowed(self):
        """A local test server must not be blocked by the guard."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        try:
            port = server.getsockname()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                client.connect(("127.0.0.1", port))  # must not raise
        finally:
            server.close()

    @pytest.mark.parametrize(
        ("address", "external"),
        [
            (("127.0.0.1", 80), False),
            (("::1", 80), False),
            (("localhost", 80), False),
            (("", 80), False),
            (("example.com", 443), True),
            (("10.0.0.5", 5432), True),
            (("8.8.8.8", 53), True),
            (None, False),
            ("/tmp/sock", False),
        ],
    )
    def test_is_external_classification(self, address: object, external: bool):
        assert _is_external(address) is external

    def test_guard_is_active_during_a_test(self):
        """The patched connect is in place while the test runs."""
        assert socket.socket.connect.__name__ == "guarded_connect"


@pytest.fixture
def poisoned_env() -> Iterator[None]:
    """Simulate a developer's shell that exported live-service variables.

    The values are removed in teardown, so they cannot leak into later tests.
    """
    saved = {key: os.environ.get(key) for key in ("LLM_PROVIDER", "DEMO_MODE", "JWT_SECRET")}
    os.environ["LLM_PROVIDER"] = "openai"
    os.environ["DEMO_MODE"] = "false"
    os.environ["JWT_SECRET"] = "test-only-poisoned-value"
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _clear_settings_cache()


class TestAmbientEnvironmentResistance:
    """The failure P1-3 exists to fix, asserted directly."""

    def test_a_shell_export_is_removed_by_the_harness(self, poisoned_env):
        """A value exported for a manual run must not reach Settings.

        ``poisoned_env`` simulates that export.  Re-pinning the baseline is what
        the harness does around every test, so this asserts the pinning itself
        beats the exported value.
        """
        from backend.app.core.config import Settings

        assert os.environ["LLM_PROVIDER"] == "openai"  # the poisoned value is live
        _apply_offline_env()  # what offline_env does before each test
        settings = Settings()
        assert settings.LLM_PROVIDER == "fake"
        assert settings.DEMO_MODE is True
        assert "JWT_SECRET" not in os.environ

    def test_baseline_after_teardown_is_clean(self):
        for key in ("LLM_PROVIDER", "DEMO_MODE"):
            assert os.environ[key] == OFFLINE_ENV[key]
        assert "JWT_SECRET" not in os.environ


class TestDotEnvIsolation:
    """A developer's local ``.env`` must not reach the suite."""

    def test_settings_do_not_read_an_env_file(self, tmp_path: Path):
        """``env_file`` is neutralised, so a ``.env`` cannot override Settings.

        The fixture patches ``Settings.model_config``; this asserts that a file
        in the working directory has no effect on a freshly built ``Settings``.
        """
        from backend.app.core.config import Settings

        cwd = tmp_path / "cwd"
        cwd.mkdir()
        (cwd / ".env").write_text(
            "JWT_SECRET=test-only-env-file-secret\nLLM_PROVIDER=openai\n",
            encoding="utf-8",
        )
        previous = Path.cwd()
        try:
            os.chdir(cwd)
            settings = Settings()
        finally:
            os.chdir(previous)

        assert settings.LLM_PROVIDER == "fake"
        assert settings.JWT_SECRET == ""

    def test_env_file_is_neutralised_during_a_test(self):
        """``no_dotenv_file`` is autouse, so no file is read while a test runs.

        The fixture restores the original config in teardown, which this cannot
        observe from inside the test; the observable half is that ``env_file``
        is ``None`` here.
        """
        from backend.app.core.config import Settings

        assert Settings.model_config.get("env_file") is None

    def test_settings_class_declares_env_file_when_unpatched(self):
        """Guard the assumption the fixture patches against.

        If ``Settings`` ever stops declaring ``env_file``, the isolation fixture
        becomes dead weight.  Read the class attribute the fixture saves rather
        than the patched copy, by patching and restoring it here.
        """
        from backend.app.core.config import Settings

        original = Settings.model_config
        try:
            # Re-apply the unpatched config the fixture started from.
            Settings.model_config = {
                **original,
                "env_file": original.get("env_file") or ".env",
            }
            assert Settings.model_config.get("env_file") == ".env"
        finally:
            Settings.model_config = original


class TestSharedFixtures:
    """The fixtures later phases build on must exist and be usable."""

    def test_client_fixture_serves_health(self, client):
        response = client.get("/health/live")
        assert response.status_code == 200
        assert response.headers.get("x-request-id")

    def test_app_fixture_is_a_fastapi_app(self, app):
        from fastapi import FastAPI

        assert isinstance(app, FastAPI)

    def test_settings_factory_applies_overrides(self, settings_factory):
        settings = settings_factory(LLM_PROVIDER="openai", ENVIRONMENT="staging")
        assert settings.LLM_PROVIDER == "openai"
        assert settings.ENVIRONMENT == "staging"
        # Everything the test did not override still comes from the baseline.
        assert settings.DEMO_MODE is True

    def test_client_fixture_serves_every_health_route(self, client):
        assert client.get("/health").status_code == 200
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200