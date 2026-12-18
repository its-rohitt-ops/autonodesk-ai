"""Application settings loaded from environment variables.

Every variable listed here corresponds to a key in ``.env.example``.
``get_settings()`` is ``lru_cache``d – restart the server after changing ``.env``.
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _generate_demo_jwt_secret() -> str:
    """Generate a random per-process JWT secret for the offline demo.

    The demo runs with no configuration at all, but a hard-coded fallback
    signing key is unsafe: anyone who knew it could forge tokens.  A random
    32-byte key generated at import time gives the demo working auth while
    keeping every deployed process distinct.  Production never reaches this
    path: ``_enforce_production_safety`` refuses to start without a
    configured secret.
    """
    return f"demo-{secrets.token_hex(32)}"



class Settings(BaseSettings):
    """Central application configuration.

    Reads from environment variables and, optionally, a ``.env`` file at the
    project root.  All field names are case-insensitive by default with
    ``pydantic-settings``.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Demo / environment ────────────────────────────────────────────────
    DEMO_MODE: bool = True
    ENVIRONMENT: str = "development"

    # ── CORS ──────────────────────────────────────────────────────────────
    CORS_ORIGINS: str = "http://localhost:3000"

    # ── JWT / Auth ────────────────────────────────────────────────────────
    JWT_SECRET: str = ""
    SUPABASE_JWT_SECRET: str = ""

    # ── Database ──────────────────────────────────────────────────────────
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/support.db"
    CHECKPOINT_DB_PATH: str = "./data/checkpoints.db"

    # ── Redis ─────────────────────────────────────────────────────────────
    REDIS_URL: str = ""
    USE_FAKE_REDIS: bool = False

    # ── LLM ───────────────────────────────────────────────────────────────
    LLM_PROVIDER: str = "fake"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = ""

    # ── Embeddings ────────────────────────────────────────────────────────
    EMBEDDING_PROVIDER: str = "fake"
    EMBEDDING_MODEL: str = ""
    EMBEDDING_DIMENSIONS: int = 384

    # ── Vector store ──────────────────────────────────────────────────────
    VECTOR_STORE: str = "memory"
    QDRANT_URL: str = ""
    QDRANT_API_KEY: str = ""
    QDRANT_COLLECTION: str = "clouddesk_knowledge"

    # ── Approval / policy ─────────────────────────────────────────────────
    APPROVAL_REQUIRED_FOR_REFUNDS: bool = True
    MAX_REFUND_WITHOUT_APPROVAL: float = 0.0

    # ── Tool / rate limits ────────────────────────────────────────────────
    TOOL_TIMEOUT_SECONDS: float = 30.0
    RATE_LIMIT_PER_MINUTE: int = 120

    # ── Sample data ───────────────────────────────────────────────────────
    SAMPLE_DATA_DIR: str = "sample_data"

    # ── LangSmith ─────────────────────────────────────────────────────────
    LANGCHAIN_TRACING_V2: bool = False
    LANGCHAIN_API_KEY: str = ""
    LANGCHAIN_PROJECT: str = "clouddesk-support"

    # ── Logging ────────────────────────────────────────────────────────────
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: str = "json"  # "json" or "text"

    # ── Validators ────────────────────────────────────────────────────────

    @field_validator("CORS_ORIGINS")
    @classmethod
    def parse_cors_origins(cls, v: str) -> str:
        """Ensure CORS_ORIGINS is a comma-separated string."""
        return v.strip()

    @model_validator(mode="after")
    def derive_effective_settings(self) -> Settings:
        """Derive convenience properties from raw env values."""
        # Supabase JWT secret overrides JWT_SECRET when set
        if self.SUPABASE_JWT_SECRET:
            self.JWT_SECRET = self.SUPABASE_JWT_SECRET
        self._enforce_production_safety()
        # Ensure data directory exists
        self._ensure_data_dir()
        return self

    _DEMO_SECRET_PREFIX = "demo-"
    _DEMO_SECRET: str = _generate_demo_jwt_secret()

    def _enforce_production_safety(self) -> None:
        """Fail fast on unsafe configuration when running in production.

        Production accepts ONLY secrets from the environment / .env:
        an empty secret, the generated demo secret, or a wildcard CORS
        origin all raise ``ValueError`` at settings load time, so a
        misconfigured server refuses to start instead of running insecure.
        """
        if self.ENVIRONMENT.lower() != "production":
            return

        effective = self.SUPABASE_JWT_SECRET or self.JWT_SECRET
        if not effective:
            raise ValueError(
                "JWT_SECRET or SUPABASE_JWT_SECRET must be set when ENVIRONMENT=production"
            )
        if effective.startswith(self._DEMO_SECRET_PREFIX):
            raise ValueError(
                "A demo JWT secret is not allowed when ENVIRONMENT=production; "
                "set JWT_SECRET or SUPABASE_JWT_SECRET"
            )
        if "*" in self.cors_origins_list:
            raise ValueError(
                "CORS_ORIGINS must not contain '*' when ENVIRONMENT=production"
            )

    def _ensure_data_dir(self) -> None:
        """Create ./data/ if it doesn't exist (SQLite databases live there).

        Only creates directories for SQLite file paths; skips Postgres/MySQL URLs.
        """
        # Only create data dir for SQLite URLs
        if self.DATABASE_URL.startswith("sqlite"):
            db_path = Path(self.DATABASE_URL.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", ""))
            if db_path.parent and not db_path.parent.exists():
                db_path.parent.mkdir(parents=True, exist_ok=True)

        # Checkpoint path — only for file-based paths, not :memory:
        if self.CHECKPOINT_DB_PATH != ":memory:":
            cp_path = Path(self.CHECKPOINT_DB_PATH)
            if cp_path.parent and not cp_path.parent.exists():
                cp_path.parent.mkdir(parents=True, exist_ok=True)

    # ── Convenience properties ────────────────────────────────────────────

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS_ORIGINS into a list."""
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def effective_jwt_secret(self) -> str:
        """Return the JWT secret, preferring the Supabase secret.

        When no secret is configured the demo mode falls back to a random
        per-process key (never a constant); production refuses to start
        without a configured secret (see ``_enforce_production_safety``).
        """
        secret = self.SUPABASE_JWT_SECRET or self.JWT_SECRET
        if not secret and self.DEMO_MODE:
            return self._DEMO_SECRET
        return secret

    @property
    def is_demo_mode(self) -> bool:
        return self.DEMO_MODE


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance.

    Because the result is cached, a ``.env`` change requires a server restart.
    """
    return Settings()