"""Startup demo bootstrap — regression for the async/sync session mismatch.

``lifespan`` calls :func:`backend.app.core.database.bootstrap_demo_data`.  It
used to run the seed through an ``AsyncSession``, so the emptiness check in
``should_bootstrap`` received a coroutine from ``AsyncSession.scalar``, never
awaited it, and silently skipped the seed: every demo table stayed empty and
``GET /api/v1/tickets`` answered "Profile not found or inactive".

Every test here starts the **real** application lifespan
(``backend.app.main.app``) against a temporary SQLite **file** database and
asserts on what the running process actually sees.  Nothing is pre-seeded: the
whole point is that startup itself must fill the database.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session as SyncSession

import backend.app.core.database as database_module
from backend.app.core.redis import reset_redis
from backend.app.models.entities import Ticket

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DATA = REPO_ROOT / "sample_data"
API = "/api/v1/tickets"

# ``sample_data/tickets.json`` is the fixture the bootstrap reads; the count is
# asserted against it rather than hard-coded, so the test does not rot when the
# demo dataset grows.  CLAUDE.md §5 documents 13 tickets.
EXPECTED_TICKETS = len(json.loads((SAMPLE_DATA / "tickets.json").read_text("utf-8")))


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def fresh_engine(tmp_path: Any) -> Iterator[Any]:
    """A sync engine on an empty per-test SQLite file; module state reset.

    ``_engine`` is cleared (not just the cached settings) so ``get_engine()``
    and ``get_sync_engine()`` both build fresh engines pointing at the same
    file.  Both are disposed afterwards — a leaked engine would hold the file
    open and break the next test on Windows.
    """
    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}", future=True)
    yield engine

    engine.dispose()
    database_module._engine = None
    database_module.reset_sync_engine()
    reset_redis()


def _ticket_count(engine: Any) -> int:
    """Rows in ``tickets`` — read on a plain Session over the same file."""
    with SyncSession(engine) as session:
        return int(session.scalar(select(func.count()).select_from(Ticket)))


# ── Tests ───────────────────────────────────────────────────────────────────


class TestLifespanSeedsDemoData:
    def test_startup_seeds_every_demo_ticket(self, fresh_engine: Any) -> None:
        """One boot of the real lifespan loads all 13 demo tickets."""
        from backend.app.main import app

        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert _ticket_count(fresh_engine) == EXPECTED_TICKETS
            assert EXPECTED_TICKETS == 13  # CLAUDE.md §5 demo scenario

    def test_seeded_rows_are_readable_by_the_api(self, fresh_engine: Any) -> None:
        """The seeded tickets are queryable through the running app.

        The reported symptom of the bug: an authenticated data route answered
        "Profile not found or inactive" because nothing had been seeded.
        """
        from backend.app.core.security import create_access_token
        from backend.app.main import app
        from backend.app.models.entities import Profile
        from backend.app.schemas.common import Role

        profile_id = "81d18d49-c678-5d42-8a9b-2a30a975f85b"
        with TestClient(app) as client:
            with SyncSession(fresh_engine) as session:
                assert session.get(Profile, profile_id) is not None, (
                    "demo-login needs a seeded profiles row"
                )
            token = create_access_token(profile_id, "sam.agent@clouddesk.demo", Role.AGENT)
            resp = client.get(API, headers={"Authorization": f"Bearer {token}"})

        assert resp.status_code == 200, resp.text
        assert len(resp.json()["items"]) == EXPECTED_TICKETS

    def test_repeated_startup_does_not_duplicate(self, fresh_engine: Any) -> None:
        """A second boot (and a second TestClient lifespan) reseeds nothing."""
        from backend.app.main import app

        with TestClient(app):
            assert _ticket_count(fresh_engine) == EXPECTED_TICKETS
        # Same database file, fresh lifespan — the second boot must be a no-op.
        with TestClient(app):
            assert _ticket_count(fresh_engine) == EXPECTED_TICKETS

    def test_demo_mode_off_leaves_the_database_empty(self, fresh_engine: Any, monkeypatch) -> None:
        """With ``DEMO_MODE=false`` startup creates tables but seeds nothing."""
        monkeypatch.setenv("DEMO_MODE", "false")
        database_module.get_settings.cache_clear()
        from backend.app.main import app

        with TestClient(app):
            assert _ticket_count(fresh_engine) == 0