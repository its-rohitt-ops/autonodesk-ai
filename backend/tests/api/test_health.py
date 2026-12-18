"""Tests for health endpoints and request-id middleware — P1-1 / N3."""

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app


@pytest.fixture
def client():
    """Create a test client for the FastAPI app."""
    with TestClient(app) as c:
        yield c


class TestHealthEndpoints:
    """Health routes should respond without I/O."""

    def test_health_returns_200(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"

    def test_health_live_returns_200(self, client):
        response = client.get("/health/live")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "alive"

    def test_health_ready_returns_200(self, client):
        response = client.get("/health/ready")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ready"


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

    def test_request_id_is_uuid_when_not_provided(self, client):
        response = client.get("/health")
        request_id = response.headers["X-Request-ID"]
        # Should be a valid UUID format (8-4-4-4-12)
        parts = request_id.split("-")
        assert len(parts) == 5
        assert len(parts[0]) == 8
        assert len(parts[1]) == 4

    def test_404_still_has_request_id(self, client):
        response = client.get("/nonexistent-route")
        assert response.status_code == 404
        assert "X-Request-ID" in response.headers