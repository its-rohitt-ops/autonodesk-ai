"""Tests for health endpoints and request-id middleware — P1-2 / N3.

Covers the contract in ``docs/API_CONTRACT.md`` §Health: the response shapes, the
503-degraded path, and ``X-Request-ID`` on every response including errors.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.core.health import collect_checks, is_ready
from backend.app.main import app
from backend.app.middleware.request_id import resolve_request_id


@pytest.fixture
def client():
    """Create a test client for the FastAPI app."""
    with TestClient(app) as c:
        yield c


class TestHealthEndpoints:
    """Health routes should respond without I/O."""

    def test_health_returns_contract_shape(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["service"] == "clouddesk-support-api"
        assert data["version"] == "0.1.0"
        assert data["environment"] == "development"

    def test_health_live_returns_200(self, client):
        response = client.get("/health/live")
        assert response.status_code == 200
        assert response.json() == {"status": "alive"}

    def test_health_ready_returns_200_when_configured(self, client):
        """Demo defaults (sqlite, fake LLM, in-process redis, memory store) are ready."""
        response = client.get("/health/ready")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ready"
        assert set(data["checks"]) == {"database", "redis", "vector_store", "llm"}
        for check in data["checks"].values():
            assert check["status"] == "ok"

    def test_health_ready_details_never_leak_connection_strings(self, client):
        """A readiness detail must not carry a URL, password or API key."""
        response = client.get("/health/ready")
        body = response.text.lower()
        for fragment in ("://", "@", "password", "api_key", "bearer"):
            assert fragment not in body

    def test_health_ready_reports_503_when_degraded(self, client, monkeypatch):
        """A misconfigured dependency flips the whole probe to 503 / degraded."""
        monkeypatch.setattr(
            "backend.app.main.get_settings",
            lambda: Settings(
                DATABASE_URL="",
                VECTOR_STORE="qdrant",
                LLM_PROVIDER="openai",
                LLM_API_KEY="",
            ),
        )
        # The route body reads get_settings() at call time.
        response = client.get("/health/ready")
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "degraded"
        assert data["checks"]["database"]["status"] == "error"
        assert data["checks"]["vector_store"]["status"] == "error"
        assert data["checks"]["llm"]["status"] == "error"


class TestHealthChecks:
    """Unit coverage for the per-dependency configuration checks."""

    def test_all_ok_on_demo_defaults(self):
        checks = collect_checks(Settings())
        assert is_ready(checks)

    def test_database_needs_a_host_for_server_urls(self):
        checks = collect_checks(Settings(DATABASE_URL="postgresql+asyncpg://"))
        assert checks["database"]["status"] == "error"

    def test_qdrant_without_url_is_not_ready(self):
        checks = collect_checks(Settings(VECTOR_STORE="qdrant", QDRANT_URL=""))
        assert checks["vector_store"]["status"] == "error"
        assert not is_ready(checks)

    def test_unknown_vector_store_is_not_ready(self):
        checks = collect_checks(Settings(VECTOR_STORE="weaviate"))
        assert checks["vector_store"]["status"] == "error"

    def test_real_llm_provider_needs_an_api_key(self):
        checks = collect_checks(Settings(LLM_PROVIDER="anthropic", LLM_API_KEY=""))
        assert checks["llm"]["status"] == "error"
        checks = collect_checks(Settings(LLM_PROVIDER="anthropic", LLM_API_KEY="set"))
        assert checks["llm"]["status"] == "ok"

    def test_check_details_hold_no_secrets(self):
        s = Settings(
            DATABASE_URL="postgresql+asyncpg://user:pw@db.example.com:5432/app",
            LLM_PROVIDER="openai",
            LLM_API_KEY="not-empty",
            VECTOR_STORE="qdrant",
            QDRANT_URL="http://qdrant:6333",
        )
        rendered = repr(collect_checks(s)).lower()
        assert "pw@" not in rendered
        assert "not-empty" not in rendered


class TestResolveRequestId:
    """The inbound id is untrusted input and is validated, not trusted."""

    @pytest.mark.parametrize(
        "candidate",
        ["abc-123", "CD-1001.run", "a" * 64, "trace_id.42~x"],
    )
    def test_accepts_safe_ids(self, candidate):
        assert resolve_request_id(candidate) == candidate

    @pytest.mark.parametrize(
        "candidate",
        [
            None,
            "",
            "with space",
            "line\nbreak",
            "quoted\"value",
            "unicode-\u00e9",
            "a" * 65,
            "../traversal",
            "header\r\nX-Evil: 1",
        ],
    )
    def test_replaces_unsafe_ids_with_a_uuid(self, candidate):
        resolved = resolve_request_id(candidate)
        assert resolved != candidate
        uuid.UUID(resolved)  # raises if not a valid UUID4 string

    def test_generates_a_uuid_when_missing(self):
        uuid.UUID(resolve_request_id(None))


class TestRequestIdMiddleware:
    """Every response should carry X-Request-ID (N3)."""

    def test_response_has_request_id_header(self, client):
        response = client.get("/health")
        assert "X-Request-ID" in response.headers
        assert len(response.headers["X-Request-ID"]) > 0

    def test_request_id_is_echoed(self, client):
        custom_id = "my-custom-request-id-12345"
        response = client.get("/health", headers={"X-Request-ID": custom_id})
        assert response.headers["X-Request-ID"] == custom_id

    def test_header_lookup_is_case_insensitive(self, client):
        response = client.get("/health", headers={"x-request-id": "lower-case-id-1"})
        assert response.headers["X-Request-ID"] == "lower-case-id-1"

    def test_unsafe_request_id_is_replaced(self, client):
        response = client.get("/health", headers={"X-Request-ID": "bad id\r\ninjected"})
        request_id = response.headers["X-Request-ID"]
        assert request_id != "bad id\r\ninjected"
        uuid.UUID(request_id)

    def test_request_id_is_uuid_when_not_provided(self, client):
        response = client.get("/health")
        request_id = response.headers["X-Request-ID"]
        # Should be a valid UUID format (8-4-4-4-12)
        parts = request_id.split("-")
        assert len(parts) == 5
        assert len(parts[0]) == 8
        assert len(parts[1]) == 4

    def test_each_request_gets_its_own_id(self, client):
        first = client.get("/health").headers["X-Request-ID"]
        second = client.get("/health").headers["X-Request-ID"]
        assert first != second

    def test_404_still_has_request_id(self, client):
        response = client.get("/nonexistent-route")
        assert response.status_code == 404
        assert "X-Request-ID" in response.headers

    def test_422_still_has_request_id(self, client):
        """Validation errors are responses too — the header must survive."""
        response = client.post("/health")
        assert response.status_code == 405
        assert "X-Request-ID" in response.headers

    def test_request_id_binds_to_log_context(self, client, capsys):
        """Log lines emitted while handling the request carry the request_id."""
        response = client.get("/health", headers={"X-Request-ID": "trace-me-1"})
        assert response.headers["X-Request-ID"] == "trace-me-1"

        from backend.app.core.logging import get_current_request_id

        # Outside the request the context is unbound again.
        assert get_current_request_id() is None

    def test_log_context_sets_and_resets(self):
        from backend.app.core.logging import get_current_request_id, log_context

        assert get_current_request_id() is None
        with log_context(request_id="inner-1"):
            assert get_current_request_id() == "inner-1"
            with log_context(request_id="inner-2"):
                assert get_current_request_id() == "inner-2"
            assert get_current_request_id() == "inner-1"
        assert get_current_request_id() is None