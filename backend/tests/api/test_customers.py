"""Customer API route tests (P4-3) — contract §4 of docs/API_TICKETS_CUSTOMERS.md.

Every route of ``backend/app/api/customers.py`` is exercised through the
in-process ``TestClient``.  The app's lifespan creates tables and seeds
``sample_data/`` into the per-test SQLite file (conftest's ``offline_env``
fixture pins the path under ``tmp_path``).  Tokens are minted via
``create_access_token`` without a DB query — fixture methods use the seeded
uuids from the sample data.

* ``GET /api/v1/customers`` — paged list, search by name/email/company,
  ``page_size`` capped at 100;
* ``GET /api/v1/customers/{id}`` — detail with subscription, workspace,
  previous tickets, memory notes; 404 for unknown;
* auth — 401 without a token, viewer reads (role check passes).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as SyncSession

from backend.app.core.redis import reset_redis
from backend.app.core.security import create_access_token
from backend.app.models.entities import Base, Customer
from backend.app.schemas.common import Role
from backend.app.services.seed_service import bootstrap_demo_data_sync

API = "/api/v1/customers"
CUSTOMER_A = "ext-customer-001"  # first seeded customer (GreenField Analytics)
PROFILE_AGENT = "81d18d49-c678-5d42-8a9b-2a30a975f85b"  # sam.agent@clouddesk.demo
PROFILE_VIEWER = "56441d7a-67ee-5b80-b7c6-f68ad7c6f232"  # vic.viewer@clouddesk.demo


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def seeded_engine(tmp_path: Any) -> Iterator[Any]:
    """A sync engine on a per-test SQLite file, tables + sample data seeded.

    Resets the ``core.database._engine`` singleton so ``get_engine()`` (inside
    the app and in routes) creates a fresh async engine pointing at the same
    file.
    """
    import backend.app.core.database as database_module

    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()

    sync_url = f"sqlite:///{tmp_path / 'test.db'}"
    engine = create_engine(sync_url, future=True)
    Base.metadata.create_all(engine)
    data_dir = (
        __import__("pathlib").Path(__file__).resolve().parents[3] / "sample_data"
    )
    with SyncSession(engine) as session:
        bootstrap_demo_data_sync(session, data_dir)
        session.commit()

    yield engine

    engine.dispose()
    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()


@pytest.fixture
def seeded_client(seeded_engine: Any) -> Iterator[TestClient]:
    """TestClient; lifespan calls ``create_tables`` + ``bootstrap_demo_data``
    (both idempotent — the DB is already seeded)."""
    from backend.app.main import app

    with TestClient(app) as client:
        yield client


@pytest.fixture
def agent_headers() -> dict[str, str]:
    token = create_access_token(PROFILE_AGENT, "sam.agent@clouddesk.demo", Role.AGENT)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def viewer_headers() -> dict[str, str]:
    token = create_access_token(PROFILE_VIEWER, "vic.viewer@clouddesk.demo", Role.VIEWER)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def customer_a(seeded_engine: Any) -> str:
    """UUID of the first seeded customer (``ext-customer-001``)."""
    with SyncSession(seeded_engine) as session:
        return session.execute(
            select(Customer).where(Customer.external_id == CUSTOMER_A)
        ).scalar_one().id


# ── Tests ───────────────────────────────────────────────────────────────────


class TestListCustomers:
    """``GET /api/v1/customers`` — contract §4.1."""

    def test_list_returns_200_with_items(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, headers=agent_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data
        assert "total" in data
        assert "page" in data
        assert "page_size" in data
        assert isinstance(data["items"], list)
        assert data["total"] >= 8  # 8 seeded customers
        assert data["page"] == 1
        assert data["page_size"] == 20

    def test_list_item_shape(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, headers=agent_headers)
        item = resp.json()["items"][0]
        # Contract §4.1 — Customer fields
        assert "id" in item
        assert "name" in item
        assert "email" in item
        assert "company" in item
        assert "plan_name" in item
        assert "status" in item
        assert "created_at" in item
        assert "region" in item

    def test_search_by_name(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, params={"search": "Acme"}, headers=agent_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1
        names = [item["name"] for item in data["items"]]
        assert any("Acme" in n for n in names)

    def test_search_by_email(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, params={"search": "greenfield"}, headers=agent_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1

    def test_search_by_company(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, params={"search": "Northern Star"}, headers=agent_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1
        companies = [item["company"] for item in data["items"]]
        assert any("Northern Star" in c for c in companies if c)

    def test_search_case_insensitive(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, params={"search": "acme"}, headers=agent_headers)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1

    def test_pagination_page_size_capped(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(
            API, params={"page_size": 200}, headers=agent_headers
        )
        assert resp.status_code == 200
        assert resp.json()["page_size"] == 100  # capped

    def test_pagination_page(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(
            API, params={"page": 2, "page_size": 3}, headers=agent_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["page"] == 2
        assert data["page_size"] == 3
        # With 8 customers and page_size 3, page 2 should have items
        assert len(data["items"]) >= 1

    def test_empty_search_returns_all(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(
            API, params={"search": ""}, headers=agent_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        # Empty search (LIKE '%%') matches everything
        assert data["total"] >= 8


class TestGetCustomerDetail:
    """``GET /api/v1/customers/{id}`` — contract §4.2."""

    def test_detail_returns_200(
        self,
        seeded_client: TestClient,
        agent_headers: dict[str, str],
        customer_a: str,
    ) -> None:
        resp = seeded_client.get(f"{API}/{customer_a}", headers=agent_headers)
        assert resp.status_code == 200
        data = resp.json()
        # Customer fields
        assert data["id"] == customer_a
        assert data["name"] == "GreenField Analytics"
        # Detail adds subscription, workspace, tickets, memory
        assert "subscription" in data
        assert "workspace" in data
        assert "tickets" in data
        assert "memory" in data

    def test_detail_with_subscription(
        self,
        seeded_client: TestClient,
        agent_headers: dict[str, str],
        customer_a: str,
    ) -> None:
        resp = seeded_client.get(f"{API}/{customer_a}", headers=agent_headers)
        data = resp.json()
        sub = data["subscription"]
        # GreenField Analytics is free tier — may or may not have subscription
        if sub is not None:
            assert "plan" in sub
            assert "seats" in sub
            assert "status" in sub

    def test_detail_tickets_are_summaries(
        self,
        seeded_client: TestClient,
        agent_headers: dict[str, str],
        customer_a: str,
    ) -> None:
        resp = seeded_client.get(f"{API}/{customer_a}", headers=agent_headers)
        data = resp.json()
        tickets = data["tickets"]
        assert isinstance(tickets, list)
        for t in tickets:
            assert "id" in t
            assert "ticket_number" in t
            assert "subject" in t
            assert "status" in t

    def test_detail_memory_is_list(
        self,
        seeded_client: TestClient,
        agent_headers: dict[str, str],
        customer_a: str,
    ) -> None:
        resp = seeded_client.get(f"{API}/{customer_a}", headers=agent_headers)
        data = resp.json()
        assert isinstance(data["memory"], list)

    def test_detail_404_for_unknown(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(f"{API}/nonexistent-id", headers=agent_headers)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "customer not found"

    def test_detail_trailing_slash_redirects_to_list(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(f"{API}/", headers=agent_headers, follow_redirects=False)
        # /customers/ → 307 redirect to /customers (the list route)
        assert resp.status_code == 307


class TestCustomerAuth:
    """Auth and RBAC for customer routes."""

    def test_no_token_returns_401(self, seeded_client: TestClient) -> None:
        resp = seeded_client.get(API)
        assert resp.status_code == 401

    def test_viewer_can_read_list(
        self, seeded_client: TestClient, viewer_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(API, headers=viewer_headers)
        assert resp.status_code == 200

    def test_viewer_can_read_detail(
        self,
        seeded_client: TestClient,
        viewer_headers: dict[str, str],
        customer_a: str,
    ) -> None:
        resp = seeded_client.get(f"{API}/{customer_a}", headers=viewer_headers)
        assert resp.status_code == 200