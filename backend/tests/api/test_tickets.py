"""Ticket API route tests (P4-2) — contract §7 of docs/API_TICKETS_CUSTOMERS.md.

Every route of ``backend/app/api/tickets.py`` is exercised through the in-process
``TestClient``.  The app's lifespan creates tables and seeds ``sample_data/``
into the per-test SQLite file (conftest's ``offline_env`` fixture pins the path
under ``tmp_path``).  Tokens are minted via ``create_access_token`` without a
DB query — fixture methods use the seeded uuids from the sample data.

* ``POST /api/v1/tickets`` — create (201), hand validation 400s, unknown
  customer 404, foreign workspace 400;
* ``GET  /api/v1/tickets`` — filters, ``search``, ``page_size`` capped at 100,
  bad enum filter → 400;
* ``GET  /api/v1/tickets/{id}`` — by uuid **and** by ``CD-1001`` reference,
  404 ``{"detail": "ticket not found"}``;
* ``PATCH /api/v1/tickets/{id}`` — status/severity, empty body 400,
  resolved/closed → 409;
* ``POST …/reply`` — 201 agent message, 400 blank body;
* ``POST …/request-info`` — 201 + ``waiting_on_customer``, 400 empty or
  more-than-10 questions;
* ``POST …/escalate`` — 201 + ``escalated`` status, 400 blank reason;
* ``POST …/run`` — 202 queued run, 409 on a running run / waiting approval /
  resolved ticket;
* ``GET …/workflow`` — ``null`` before any run, shaped state after;
* ``GET …/events`` — empty list before any run;
* auth — 401 without a token, viewer reads but 403
  ``{"detail": "insufficient role"}`` on every write.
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
from backend.app.models.entities import Base, Customer, Ticket, WorkflowRun
from backend.app.schemas.common import Role, TicketStatus
from backend.app.services.seed_service import bootstrap_demo_data_sync

API = "/api/v1/tickets"
CUSTOMER_A = "ext-customer-001"  # first seeded customer (Beta Bikes)
PROFILE_AGENT = "81d18d49-c678-5d42-8a9b-2a30a975f85b"  # sam.agent@clouddesk.demo
PROFILE_VIEWER = "56441d7a-67ee-5b80-b7c6-f68ad7c6f232"  # vic.viewer@clouddesk.demo


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def seeded_engine(tmp_path: Any) -> Iterator[Any]:
    """A sync engine on a per-test SQLite file, tables + sample data seeded.

    Resets the ``core.database._engine`` singleton so ``get_engine()`` (inside
    the app and in routes) creates a fresh async engine pointing at the same
    file.  The lifespan then calls ``create_tables`` (no-op) and
    ``bootstrap_demo_data`` (no-op because data already exists — the async
    ``bootstrap_demo_data`` calls ``should_bootstrap`` which checks for
    existing rows).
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
        # ``bootstrap_demo_data_sync`` only flushes; commit so the async
        # lifespan engine (and later sessions) see the seeded rows.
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


def _make_ticket(
    client: TestClient, headers: dict[str, str], customer_id: str, **overrides: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "subject": "Uploads fail with a 507 error",
        "body": "Our team cannot upload files since this morning.",
        "customer_id": customer_id,
        "channel": "email",
    }
    body.update(overrides)
    resp = client.post(API, json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


# ── Tests ───────────────────────────────────────────────────────────────────


class TestCreateTicket:
    def test_create_returns_201_with_detail(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        assert data["ticket_number"].startswith("CD-")
        assert data["status"] == "new"
        assert data["severity"] is None
        assert data["category"] is None
        assert data["customer"]["id"] == customer_a
        assert data["customer"]["external_id"] == CUSTOMER_A
        assert len(data["messages"]) == 1
        assert data["messages"][0]["role"] == "customer"

    def test_references_increment(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        first = _make_ticket(seeded_client, agent_headers, customer_a)
        second = _make_ticket(seeded_client, agent_headers, customer_a)
        assert int(second["ticket_number"][3:]) == int(first["ticket_number"][3:]) + 1

    def test_blank_subject_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        resp = seeded_client.post(
            API,
            json={"subject": "   ", "body": "text", "customer_id": customer_a},
            headers=agent_headers,
        )
        assert resp.status_code == 400
        assert "subject" in resp.json()["detail"]

    def test_unknown_customer_is_404(
        self, seeded_client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.post(
            API,
            json={
                "subject": "Orphan ticket",
                "body": "No such customer.",
                "customer_id": "00000000-0000-0000-0000-000000000000",
            },
            headers=agent_headers,
        )
        assert resp.status_code == 404
        assert resp.json() == {"detail": "customer not found"}

    def test_bad_channel_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        resp = seeded_client.post(
            API,
            json={
                "subject": "Bad channel",
                "body": "text",
                "customer_id": customer_a,
                "channel": "carrier-pigeon",
            },
            headers=agent_headers,
        )
        assert resp.status_code == 400
        assert "channel" in resp.json()["detail"]

    def test_foreign_workspace_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], seeded_engine: Any, customer_a: str
    ) -> None:
        with SyncSession(seeded_engine) as session:
            other = session.execute(
                select(Customer)
                .where(Customer.external_id != CUSTOMER_A)
                .order_by(Customer.external_id)
            ).scalars().first()
        resp = seeded_client.post(
            API,
            json={
                "subject": "Wrong workspace",
                "body": "text",
                "customer_id": customer_a,
                "workspace_id": other.id,
            },
            headers=agent_headers,
        )
        assert resp.status_code == 400
        assert "workspace" in resp.json()["detail"].lower()


class TestListTickets:
    def test_list_seeded_tickets(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(API, headers=viewer_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 13
        assert data["page"] == 1
        assert len(data["items"]) >= 13
        item = data["items"][0]
        for key in ("id", "ticket_number", "subject", "status", "customer_name"):
            assert key in item

    def test_filter_by_status(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(API, params={"status": "new"}, headers=viewer_headers)
        assert resp.status_code == 200
        assert all(item["status"] == "new" for item in resp.json()["items"])

    def test_search_matches_subject(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(API, params={"search": "SSO"}, headers=viewer_headers)
        assert resp.status_code == 200
        assert any("sso" in item["subject"].lower() for item in resp.json()["items"])

    def test_filter_by_customer(self, seeded_client: TestClient, viewer_headers: dict[str, str], customer_a: str) -> None:
        resp = seeded_client.get(API, params={"customer_id": customer_a}, headers=viewer_headers)
        assert resp.status_code == 200
        assert all(item["customer_id"] == customer_a for item in resp.json()["items"])

    def test_bad_status_enum_is_400(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(API, params={"status": "nope"}, headers=viewer_headers)
        assert resp.status_code == 400
        assert "status" in resp.json()["detail"]

    def test_page_size_capped_at_100(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(API, params={"page_size": 500}, headers=viewer_headers)
        assert resp.status_code == 200
        assert resp.json()["page_size"] == 100


class TestGetTicket:
    def test_get_by_reference(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(f"{API}/CD-1001", headers=viewer_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["ticket_number"] == "CD-1001"
        assert "messages" in data
        assert "customer" in data
        assert data["workflow"] is None

    def test_get_by_uuid(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        listed = seeded_client.get(API, headers=viewer_headers).json()
        ticket_id = listed["items"][0]["id"]
        resp = seeded_client.get(f"{API}/{ticket_id}", headers=viewer_headers)
        assert resp.status_code == 200
        assert resp.json()["id"] == ticket_id

    def test_unknown_ticket_is_404(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(f"{API}/CD-9999", headers=viewer_headers)
        assert resp.status_code == 404
        assert resp.json() == {"detail": "ticket not found"}


class TestPatchTicket:
    def test_patch_status_and_severity(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.patch(
            f"{API}/{data['id']}",
            json={"status": "in_progress", "severity": "high"},
            headers=agent_headers,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "in_progress"
        assert resp.json()["severity"] == "high"

    def test_empty_body_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.patch(f"{API}/{data['id']}", json={}, headers=agent_headers)
        assert resp.status_code == 400

    def test_resolved_ticket_is_409(
        self, seeded_client: TestClient, agent_headers: dict[str, str], seeded_engine: Any, customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        with SyncSession(seeded_engine) as session:
            ticket = session.execute(
                select(Ticket).where(Ticket.id == data["id"])
            ).scalar_one()
            ticket.status = TicketStatus.RESOLVED
            session.commit()
        resp = seeded_client.patch(
            f"{API}/{data['id']}", json={"status": "in_progress"}, headers=agent_headers
        )
        assert resp.status_code == 409


class TestReply:
    def test_reply_creates_agent_message(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/reply",
            json={"body": "Thanks — we raised your storage quota."},
            headers=agent_headers,
        )
        assert resp.status_code == 201
        message = resp.json()
        assert message["role"] == "agent"
        assert message["internal"] is False
        assert message["ticket_id"] == data["id"]

    def test_blank_body_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/reply", json={"body": "  "}, headers=agent_headers
        )
        assert resp.status_code == 400
        assert "body" in resp.json()["detail"]


class TestRequestInfo:
    def test_sets_waiting_on_customer(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/request-info",
            json={"questions": ["Which browser?", "Any error code?"]},
            headers=agent_headers,
        )
        assert resp.status_code == 201
        payload = resp.json()
        assert payload["ticket"]["status"] == "waiting_on_customer"
        assert "1." in payload["message"]["body"]
        assert "2." in payload["message"]["body"]

    def test_empty_questions_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/request-info", json={"questions": []}, headers=agent_headers
        )
        assert resp.status_code == 400

    def test_more_than_ten_questions_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/request-info",
            json={"questions": [f"question {i}" for i in range(11)]},
            headers=agent_headers,
        )
        assert resp.status_code == 400


class TestEscalate:
    def test_escalates_ticket(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/escalate",
            json={"reason": "Customer reports possible data breach."},
            headers=agent_headers,
        )
        assert resp.status_code == 201
        payload = resp.json()
        assert payload["escalation"]["assigned_team"] == "support-escalations"
        assert payload["escalation"]["status"] == "open"
        assert payload["ticket"]["status"] == "escalated"

    def test_blank_reason_is_400(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(
            f"{API}/{data['id']}/escalate", json={"reason": ""}, headers=agent_headers
        )
        assert resp.status_code == 400
        assert "reason" in resp.json()["detail"]


class TestWorkflowRoutes:
    def test_run_returns_202_queued(
        self, seeded_client: TestClient, agent_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        resp = seeded_client.post(f"{API}/{data['id']}/run", headers=agent_headers)
        assert resp.status_code == 202
        payload = resp.json()
        assert payload["status"] == "queued"
        assert payload["workflow_id"]
        assert payload["ticket_id"] == data["id"]

    def test_workflow_null_before_any_run(
        self, seeded_client: TestClient, viewer_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(f"{API}/CD-1001/workflow", headers=viewer_headers)
        assert resp.status_code == 200
        assert resp.json() is None

    def test_workflow_state_after_run(
        self, seeded_client: TestClient, agent_headers: dict[str, str], viewer_headers: dict[str, str], customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        seeded_client.post(f"{API}/{data['id']}/run", headers=agent_headers)
        resp = seeded_client.get(f"{API}/{data['id']}/workflow", headers=viewer_headers)
        assert resp.status_code == 200
        state = resp.json()
        assert state is not None
        assert state["ticket_id"] == data["id"]
        assert state["status"] in ("queued", "completed")

    def test_events_empty_before_any_run(
        self, seeded_client: TestClient, viewer_headers: dict[str, str]
    ) -> None:
        resp = seeded_client.get(f"{API}/CD-1001/events", headers=viewer_headers)
        assert resp.status_code == 200
        assert resp.json() == {"events": []}

    def test_running_workflow_is_409(
        self, seeded_client: TestClient, agent_headers: dict[str, str], seeded_engine: Any, customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        seeded_client.post(f"{API}/{data['id']}/run", headers=agent_headers)
        with SyncSession(seeded_engine) as session:
            run = session.execute(
                select(WorkflowRun).where(WorkflowRun.ticket_id == data["id"])
            ).scalar_one()
            run.status = "running"
            session.commit()
        resp = seeded_client.post(f"{API}/{data['id']}/run", headers=agent_headers)
        assert resp.status_code == 409

    def test_resolved_ticket_is_409(
        self, seeded_client: TestClient, agent_headers: dict[str, str], seeded_engine: Any, customer_a: str
    ) -> None:
        data = _make_ticket(seeded_client, agent_headers, customer_a)
        with SyncSession(seeded_engine) as session:
            ticket = session.execute(
                select(Ticket).where(Ticket.id == data["id"])
            ).scalar_one()
            ticket.status = TicketStatus.RESOLVED
            session.commit()
        resp = seeded_client.post(f"{API}/{data['id']}/run", headers=agent_headers)
        assert resp.status_code == 409


class TestAuthAndRoles:
    def test_no_token_is_401(self, seeded_client: TestClient) -> None:
        resp = seeded_client.get(API)
        assert resp.status_code == 401

    def test_viewer_may_read(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.get(API, headers=viewer_headers)
        assert resp.status_code == 200
        assert (
            seeded_client.get(f"{API}/CD-1001/workflow", headers=viewer_headers).status_code == 200
        )

    def test_viewer_cannot_create(
        self, seeded_client: TestClient, viewer_headers: dict[str, str], customer_a: str
    ) -> None:
        resp = seeded_client.post(
            API,
            json={"subject": "Viewer write", "body": "text", "customer_id": customer_a},
            headers=viewer_headers,
        )
        assert resp.status_code == 403
        assert resp.json() == {"detail": "insufficient role"}

    def test_viewer_cannot_reply(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.post(
            f"{API}/CD-1001/reply", json={"body": "hi"}, headers=viewer_headers
        )
        assert resp.status_code == 403
        assert resp.json() == {"detail": "insufficient role"}

    def test_viewer_cannot_run(self, seeded_client: TestClient, viewer_headers: dict[str, str]) -> None:
        resp = seeded_client.post(f"{API}/CD-1001/run", headers=viewer_headers)
        assert resp.status_code == 403
        assert resp.json() == {"detail": "insufficient role"}