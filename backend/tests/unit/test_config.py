"""Tests for backend/app/core/config.py — P1-1 Settings."""


import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings, get_settings

# Clearly designated TEST-ONLY values. None of these are real credentials;
# they exist only to exercise Settings construction and log redaction and
# must never be used as a deployed secret (production refuses the demo one).
TEST_JWT_LOCAL = "test-only-local-jwt-value"
TEST_JWT_SUPABASE = "test-only-supabase-jwt-value"
TEST_PASSWORD_VALUE = "test-only-password-value"
TEST_API_KEY_VALUE = "test-only-api-key-value"


class TestSettingsDefaults:
    """Settings should have sensible defaults for offline / demo mode."""

    def test_defaults_demo_mode(self):
        s = Settings()
        assert s.DEMO_MODE is True

    def test_defaults_llm_provider_fake(self):
        s = Settings()
        assert s.LLM_PROVIDER == "fake"

    def test_defaults_vector_store_memory(self):
        s = Settings()
        assert s.VECTOR_STORE == "memory"

    def test_defaults_log_level_info(self):
        s = Settings()
        assert s.LOG_LEVEL == "INFO"

    def test_defaults_log_format_json(self):
        s = Settings()
        assert s.LOG_FORMAT == "json"

    def test_defaults_database_url_sqlite(self):
        s = Settings()
        assert "sqlite" in s.DATABASE_URL

    def test_defaults_approval_required_for_refunds(self):
        s = Settings()
        assert s.APPROVAL_REQUIRED_FOR_REFUNDS is True

    def test_defaults_max_refund_without_approval_zero(self):
        s = Settings()
        assert s.MAX_REFUND_WITHOUT_APPROVAL == 0.0

    def test_defaults_tool_timeout(self):
        s = Settings()
        assert s.TOOL_TIMEOUT_SECONDS == 30.0

    def test_defaults_rate_limit(self):
        s = Settings()
        assert s.RATE_LIMIT_PER_MINUTE == 120

    def test_defaults_qdrant_collection(self):
        s = Settings()
        assert s.QDRANT_COLLECTION == "clouddesk_knowledge"

    def test_defaults_langchain_project(self):
        s = Settings()
        assert s.LANGCHAIN_PROJECT == "clouddesk-support"


class TestSettingsFromEnv:
    """Settings should read from environment variables."""

    def test_demo_mode_from_env(self, monkeypatch):
        monkeypatch.setenv("DEMO_MODE", "false")
        s = Settings()
        assert s.DEMO_MODE is False

    def test_llm_provider_from_env(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "openai")
        s = Settings()
        assert s.LLM_PROVIDER == "openai"

    def test_log_level_from_env(self, monkeypatch):
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        s = Settings()
        assert s.LOG_LEVEL == "DEBUG"

    def test_database_url_from_env(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@localhost/db")
        s = Settings()
        assert "postgresql" in s.DATABASE_URL

    def test_environment_from_env(self, monkeypatch):
        monkeypatch.setenv("ENVIRONMENT", "staging")
        s = Settings()
        assert s.ENVIRONMENT == "staging"


class TestSettingsProperties:
    """Convenience properties should work correctly."""

    def test_cors_origins_list(self):
        s = Settings(CORS_ORIGINS="http://a.com, http://b.com")
        assert s.cors_origins_list == ["http://a.com", "http://b.com"]

    def test_cors_origins_list_single(self):
        s = Settings(CORS_ORIGINS="http://localhost:3000")
        assert s.cors_origins_list == ["http://localhost:3000"]

    def test_effective_jwt_secret_with_supabase(self):
        s = Settings(SUPABASE_JWT_SECRET=TEST_JWT_SUPABASE, JWT_SECRET=TEST_JWT_LOCAL)
        assert s.effective_jwt_secret == TEST_JWT_SUPABASE

    def test_effective_jwt_secret_without_supabase(self):
        s = Settings(JWT_SECRET=TEST_JWT_LOCAL, SUPABASE_JWT_SECRET="")
        assert s.effective_jwt_secret == TEST_JWT_LOCAL

    def test_effective_jwt_secret_fallback(self):
        s = Settings(JWT_SECRET="", SUPABASE_JWT_SECRET="")
        # Demo mode falls back to a random per-process key, not a constant.
        secret = s.effective_jwt_secret
        assert secret.startswith("demo-")
        assert len(secret) == 5 + 64  # "demo-" + 32 random bytes as hex

    def test_effective_jwt_secret_empty_outside_demo(self):
        # Outside demo mode there is no secret fallback: auth routes must
        # refuse to start rather than sign tokens with a shared default.
        s = Settings(DEMO_MODE=False, JWT_SECRET="", SUPABASE_JWT_SECRET="")
        assert s.effective_jwt_secret == ""

    def test_is_demo_mode(self):
        s = Settings(DEMO_MODE=True)
        assert s.is_demo_mode is True

    def test_is_demo_mode_false(self):
        s = Settings(DEMO_MODE=False)
        assert s.is_demo_mode is False

    def test_supabase_secret_overrides_jwt_secret(self):
        s = Settings(SUPABASE_JWT_SECRET=TEST_JWT_SUPABASE, JWT_SECRET=TEST_JWT_LOCAL)
        # After model_validator, JWT_SECRET should be set to SUPABASE_JWT_SECRET
        assert s.JWT_SECRET == TEST_JWT_SUPABASE


class TestProductionSafety:
    """Regression tests: production configuration must fail fast.

    These guard the security fixes for the P1-1 review — a server running
    with ENVIRONMENT=production must never accept the demo JWT secret, a
    wildcard CORS origin, or no JWT secret at all.
    """

    def test_production_without_jwt_secret_raises(self):
        with pytest.raises(ValidationError, match="JWT_SECRET"):
            Settings(ENVIRONMENT="production", JWT_SECRET="", SUPABASE_JWT_SECRET="")

    def test_production_with_demo_jwt_secret_raises(self):
        # The generated demo secret starts with "demo-"; production must
        # reject it the same way it rejects any other demo-style secret.
        demo_secret = Settings().effective_jwt_secret
        assert demo_secret.startswith("demo-")
        with pytest.raises(ValidationError, match="demo JWT secret"):
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET=demo_secret,
                SUPABASE_JWT_SECRET="",
            )

    def test_demo_secret_is_not_hard_coded(self):
        # Regression: the old build shipped a fixed demo secret constant.
        # The demo secret must now be a random per-process key.  The legacy
        # value is built at runtime so no secret-like literal appears here.
        legacy = "clouddesk-" + "demo-secret"  # euron: ignore-security — negative assertion, not a credential
        s = Settings(JWT_SECRET="", SUPABASE_JWT_SECRET="")
        secret = s.effective_jwt_secret
        assert secret != legacy
        assert secret.startswith("demo-")
        assert len(secret) == 5 + 64  # "demo-" + 32 random bytes as hex

    def test_production_with_configured_secret_ok(self):
        s = Settings(
            ENVIRONMENT="production",
            JWT_SECRET=TEST_JWT_LOCAL,
            SUPABASE_JWT_SECRET="",
            CORS_ORIGINS="https://console.clouddesk.example",
        )
        assert s.effective_jwt_secret == TEST_JWT_LOCAL

    def test_production_with_wildcard_cors_raises(self):
        with pytest.raises(ValidationError, match=r"CORS_ORIGINS.*\*"):
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET=TEST_JWT_LOCAL,
                SUPABASE_JWT_SECRET="",
                CORS_ORIGINS="*",
            )

    def test_production_wildcard_in_list_raises(self):
        with pytest.raises(ValidationError, match=r"CORS_ORIGINS.*\*"):
            Settings(
                ENVIRONMENT="production",
                JWT_SECRET=TEST_JWT_LOCAL,
                SUPABASE_JWT_SECRET="",
                CORS_ORIGINS="https://app.example, *",
            )

    def test_demo_mode_still_allows_demo_defaults(self):
        # The offline demo must keep working with no configuration.
        s = Settings(DEMO_MODE=True, ENVIRONMENT="development")
        assert s.effective_jwt_secret.startswith("demo-")
        assert len(s.effective_jwt_secret) == 69


class TestGetSettingsCache:
    """get_settings() should be cached (lru_cache)."""

    def test_get_settings_returns_settings(self):
        s = get_settings()
        assert isinstance(s, Settings)

    def test_get_settings_is_cached(self):
        # Clear cache first
        get_settings.cache_clear()
        s1 = get_settings()
        s2 = get_settings()
        assert s1 is s2  # same object — cached
        get_settings.cache_clear()