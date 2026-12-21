"""Knowledge API route tests (P5-4) — contract §Knowledge base.

Every route of ``backend/app/api/knowledge.py`` is exercised through the
in-process ``TestClient``.  The app's lifespan (P5-4) indexes the knowledge
base into the in-memory vector store when it starts empty, so ``POST
/knowledge/search`` works out of the box; the admin reindex route is
checked separately (200 for admin, 403 for agent/viewer).

* ``POST /api/v1/knowledge/search`` — 200 with ``{results, mode, took_ms}``,
  the MFA recovery article in the top 3 for the demo query (PLAN_PHASE.md
  exit criterion), mode validation, ``top_k`` bounds, blank query → 400,
  malformed JSON → 400, viewer can search, no token → 401.
* ``POST /api/v1/knowledge/reindex`` — 200 ``{indexed}`` for admin,
  403 ``{"detail": "insufficient role"}`` for agent and viewer.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session as SyncSession

from backend.app.core.redis import reset_redis
from backend.app.core.security import create_access_token
from backend.app.models.entities import Base
from backend.app.schemas.common import Role
from backend.app.services.knowledge_service import reset_knowledge_service
from backend.app.services.seed_service import bootstrap_demo_data_sync

API_SEARCH = "/api/v1/knowledge/search"
API_REINDEX = "/api/v1/knowledge/reindex"

PROFILE_ADMIN = "7029f7ff-2895-59c7-90b0-473d69374127"  # admin@clouddesk.demo
PROFILE_AGENT = "81d18d49-c678-5d42-8a9b-2a30a975f85b"  # sam.agent@clouddesk.demo
PROFILE_VIEWER = "56441d7a-67ee-5b80-b7c6-f68ad7c6f232"  # vic.viewer@clouddesk.demo


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def seeded_engine(tmp_path: Any) -> Iterator[Any]:
    """A sync engine on a per-test SQLite file with sample data seeded.

    Mirrors ``test_tickets.py`` so the lifespan sees a ready database and
    only the knowledge bootstrap remains to do.
    """
    from pathlib import Path

    import backend.app.core.database as database_module

    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()
    reset_knowledge_service()

    sync_url = f"sqlite:///{tmp_path / 'test.db'}"
    engine = create_engine(sync_url, future=True)
    Base.metadata.create_all(engine)
    data_dir = Path(__file__).resolve().parents[3] / "sample_data"
    with SyncSession(engine) as session:
        bootstrap_demo_data_sync(session, data_dir)
        session.commit()

    yield engine

    engine.dispose()
    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()
    reset_knowledge_service()


@pytest.fixture
def client(seeded_engine: Any) -> Iterator[TestClient]:
    """TestClient; the lifespan indexes the KB into the in-memory store."""
    from backend.app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def admin_headers() -> dict[str, str]:
    token = create_access_token(PROFILE_ADMIN, "admin@clouddesk.demo", Role.ADMIN)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def agent_headers() -> dict[str, str]:
    token = create_access_token(PROFILE_AGENT, "sam.agent@clouddesk.demo", Role.AGENT)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def viewer_headers() -> dict[str, str]:
    token = create_access_token(PROFILE_VIEWER, "vic.viewer@clouddesk.demo", Role.VIEWER)
    return {"Authorization": f"Bearer {token}"}


# ── POST /knowledge/search ──────────────────────────────────────────────────


class TestSearch:
    def test_returns_200_with_contract_shape(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(
            API_SEARCH, json={"query": "MFA recovery"}, headers=agent_headers
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"results", "mode", "took_ms"}
        assert data["mode"] == "hybrid"
        assert isinstance(data["took_ms"], (int, float))
        assert data["took_ms"] >= 0
        assert len(data["results"]) > 0

    def test_evidence_shape_matches_contract(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(
            API_SEARCH, json={"query": "MFA recovery"}, headers=agent_headers
        )
        assert resp.status_code == 200
        evidence = resp.json()["results"][0]
        assert set(evidence) == {
            "id",
            "title",
            "source",
            "snippet",
            "score",
            "article_id",
            "url",
            "heading",
            "category",
            "tags",
        }
        assert evidence["source"].startswith("kb://")
        assert evidence["url"].startswith("/knowledge/")

    def test_mfa_query_returns_mfa_article_in_top_3(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        """PLAN_PHASE.md exit: the MFA query surfaces the MFA article top-3."""
        resp = client.post(
            API_SEARCH, json={"query": "MFA recovery locked out"}, headers=agent_headers
        )
        assert resp.status_code == 200
        articles = [r["article_id"] for r in resp.json()["results"][:3]]
        assert "mfa-recovery" in articles

    def test_mode_semantic_and_keyword(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        for mode in ("semantic", "keyword"):
            resp = client.post(
                API_SEARCH,
                json={"query": "refund", "mode": mode},
                headers=agent_headers,
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["mode"] == mode

    def test_top_k_limits_results(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(
            API_SEARCH,
            json={"query": "MFA recovery", "top_k": 2},
            headers=agent_headers,
        )
        assert resp.status_code == 200
        assert len(resp.json()["results"]) <= 2

    def test_repeat_query_is_served_from_the_short_term_cache(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        """P8-1: the second identical search reads the 300 s retrieval cache.

        The cached response is byte-identical in ``results``; ``took_ms`` is 0
        because the retriever never runs on a hit.
        """
        body = {"query": "MFA recovery steps", "top_k": 3, "mode": "hybrid"}

        first = client.post(API_SEARCH, json=body, headers=agent_headers)
        assert first.status_code == 200, first.text
        assert first.json()["results"]

        second = client.post(API_SEARCH, json=body, headers=agent_headers)
        assert second.status_code == 200, second.text
        assert second.json()["results"] == first.json()["results"]
        assert second.json()["took_ms"] == 0

    def test_blank_query_returns_400(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(API_SEARCH, json={"query": "  "}, headers=agent_headers)
        assert resp.status_code == 400
        assert "detail" in resp.json()

    def test_missing_query_returns_400(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(API_SEARCH, json={}, headers=agent_headers)
        assert resp.status_code == 400

    def test_unknown_mode_returns_400(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(
            API_SEARCH,
            json={"query": "refund", "mode": "magic"},
            headers=agent_headers,
        )
        assert resp.status_code == 400

    def test_malformed_json_returns_400(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(
            API_SEARCH,
            content=b"{not json",
            headers={**agent_headers, "Content-Type": "application/json"},
        )
        assert resp.status_code == 400

    def test_viewer_can_search(
        self, client: TestClient, viewer_headers: dict[str, str]
    ) -> None:
        """Search is a read; viewer (rank 1) is allowed."""
        resp = client.post(
            API_SEARCH, json={"query": "MFA recovery"}, headers=viewer_headers
        )
        assert resp.status_code == 200

    def test_no_token_returns_401(self, client: TestClient) -> None:
        resp = client.post(API_SEARCH, json={"query": "MFA recovery"})
        assert resp.status_code == 401


# ── POST /knowledge/reindex ─────────────────────────────────────────────────


class TestReindex:
    def test_admin_reindex_returns_200(
        self, client: TestClient, admin_headers: dict[str, str]
    ) -> None:
        resp = client.post(API_REINDEX, headers=admin_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == {"indexed"}
        assert data["indexed"] > 0

    def test_agent_reindex_returns_403(
        self, client: TestClient, agent_headers: dict[str, str]
    ) -> None:
        resp = client.post(API_REINDEX, headers=agent_headers)
        assert resp.status_code == 403
        assert resp.json() == {"detail": "insufficient role"}

    def test_viewer_reindex_returns_403(
        self, client: TestClient, viewer_headers: dict[str, str]
    ) -> None:
        resp = client.post(API_REINDEX, headers=viewer_headers)
        assert resp.status_code == 403
        assert resp.json() == {"detail": "insufficient role"}

    def test_no_token_reindex_returns_401(self, client: TestClient) -> None:
        resp = client.post(API_REINDEX)
        assert resp.status_code == 401

    def test_reindex_then_search_still_works(
        self, client: TestClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
    ) -> None:
        """Reindex replaces the collection; search keeps working after."""
        reindex = client.post(API_REINDEX, headers=admin_headers)
        assert reindex.status_code == 200
        first_count = reindex.json()["indexed"]

        search = client.post(
            API_SEARCH, json={"query": "MFA recovery"}, headers=agent_headers
        )
        assert search.status_code == 200
        assert len(search.json()["results"]) > 0

        # Reindex again — stable ids mean the count stays the same.
        reindex2 = client.post(API_REINDEX, headers=admin_headers)
        assert reindex2.json()["indexed"] == first_count