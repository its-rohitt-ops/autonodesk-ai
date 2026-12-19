"""Tests for the demo data bootstrap (P2-4).

Tests the seed service independently of the FastAPI lifespan so that
a missing ``greenlet`` in the async engine does not block validation.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.models.entities import SupportArticle
from backend.app.services.seed_service import (
    _split_front_matter,
    bootstrap_demo_data_sync,
    build_rows,
    load_json,
    load_knowledge_base,
    seed_uuid,
    should_bootstrap,
)

SAMPLE_DATA = Path(__file__).resolve().parents[3] / "sample_data"


# ── helpers ────────────────────────────────────────────────────────────


def _make_session(db_path: Path):
    """Return a sync SQLAlchemy Session connected to ``db_path``."""
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{db_path}")
    from backend.app.models.entities import Base

    Base.metadata.create_all(engine)
    return __import__("sqlalchemy").orm.Session(engine)


# ── unit tests ─────────────────────────────────────────────────────────


class TestSeedUuid:
    def test_deterministic(self):
        """Same key → same UUID every time."""
        assert seed_uuid("customer-1") == seed_uuid("customer-1")

    def test_different_keys(self):
        """Different keys → different UUIDs."""
        assert seed_uuid("customer-1") != seed_uuid("customer-2")

    def test_format(self):
        """Output is a valid UUID hex string with dashes."""
        u = seed_uuid("any-key")
        assert len(u) == 36
        assert u.count("-") == 4


class TestLoadJson:
    def test_loads_existing_file(self, tmp_path):
        """A JSON array at the expected path is loaded."""
        path = tmp_path / "test.json"
        path.write_text('[{"a": 1}]', encoding="utf-8")
        result = load_json(tmp_path, "test.json")
        assert result == [{"a": 1}]

    def test_raises_for_non_array(self, tmp_path):
        """A dict at the root raises TypeError."""
        path = tmp_path / "bad.json"
        path.write_text('{"not": "an array"}', encoding="utf-8")
        with pytest.raises(TypeError, match="expected a JSON array"):
            load_json(tmp_path, "bad.json")


class TestSplitFrontMatter:
    def test_no_front_matter(self):
        """Plain markdown without ``---`` returns empty meta."""
        meta, body = _split_front_matter("Hello world")
        assert meta == {}
        assert body == "Hello world"

    def test_with_front_matter(self):
        """Well-formed front matter is parsed."""
        text = "---\ntitle: Password Reset\ncategory: login_issue\ntags: [auth, security]\n---\n# Content"
        meta, body = _split_front_matter(text)
        assert meta.get("title") == "Password Reset"
        assert meta.get("category") == "login_issue"
        assert meta.get("tags") == ["auth", "security"]
        assert "# Content" in body

    def test_missing_closing_marker(self):
        """Only the opening ``---`` but no closing one → body as-is."""
        text = "---\ntitle: Broken\n\nHello"
        meta, body = _split_front_matter(text)
        assert meta == {}
        assert "Hello" in body


class TestBuildRows:
    def test_tickets_strip_category_severity(self):
        """``build_rows`` for tickets removes category and severity keys."""
        records = [
            {
                "reference": "CD-9999",
                "customer_id": "x",
                "subject": "x",
                "body": "x",
                "channel": "email",
                "category": "billing",
                "severity": "high",
            }
        ]
        rows = build_rows("tickets.json", records)
        assert "category" not in rows[0]
        assert "severity" not in rows[0]

    def test_profiles_keep_id(self):
        """Verbatim files (profiles) keep their ``id`` key."""
        records = [
            {"id": "abc", "email": "a@b.c", "full_name": "A", "role": "admin", "is_active": True}
        ]
        rows = build_rows("profiles.json", records)
        assert rows[0]["id"] == "abc"

    def test_subscriptions_gets_uuid(self):
        """Subscriptions without an ``id`` get a deterministic one."""
        records = [
            {
                "customer_id": "c1",
                "plan_tier": "pro",
                "seats": 1,
                "monthly_price": 10,
                "status": "active",
            }
        ]
        rows = build_rows("subscriptions.json", records)
        assert len(rows[0]["id"]) == 36


class TestLoadKnowledgeBase:
    def test_returns_articles(self):
        """Every .md file in sample_data/knowledge_base is returned as a dict."""
        articles = load_knowledge_base(SAMPLE_DATA)
        assert len(articles) == 15
        slugs = {a["slug"] for a in articles}
        assert "password-reset-guide" in slugs
        assert "mfa-recovery" in slugs

    def test_each_article_has_required_keys(self):
        """Each article dict carries id, slug, title, body, category, is_published."""
        for a in load_knowledge_base(SAMPLE_DATA):
            for key in ("id", "slug", "title", "body", "category", "is_published"):
                assert key in a, f"{a['slug']} missing {key}"

    def test_article_ids_deterministic(self):
        """Loading twice yields the same UUIDs."""
        articles1 = {a["slug"]: a["id"] for a in load_knowledge_base(SAMPLE_DATA)}
        articles2 = {a["slug"]: a["id"] for a in load_knowledge_base(SAMPLE_DATA)}
        assert articles1 == articles2


class TestShouldBootstrap:
    def test_false_when_mode_off(self, tmp_path):
        """Returns False when ``demo_mode`` is False regardless of DB state."""
        s = _make_session(tmp_path / "empty.db")
        assert not should_bootstrap(s, demo_mode=False)
        s.close()

    def test_true_when_empty(self, tmp_path):
        """Returns True when demo_mode=True and DB has no rows."""
        s = _make_session(tmp_path / "empty2.db")
        assert should_bootstrap(s, demo_mode=True)
        s.close()

    def test_false_when_rows_exist(self, tmp_path):
        """Returns True when demo_mode=True but DB already has customers."""
        s = _make_session(tmp_path / "seeded.db")
        records = [
            {
                "id": seed_uuid("customer-1"),
                "external_id": "e1",
                "name": "C1",
                "email": "c1@x.com",
                "company": "Co",
                "plan_tier": "pro",
                "is_enterprise": False,
            }
        ]
        rows = build_rows("customers.json", records)
        from backend.app.models.entities import Customer

        for r in rows:
            s.add(Customer(**r))
        s.flush()

        assert not should_bootstrap(s, demo_mode=True)
        s.close()


# ── integration test ───────────────────────────────────────────────────


class TestBootstrapIntegration:
    def test_full_bootstrap(self, tmp_path):
        """Loading all demo files into a fresh DB inserts every expected row."""
        from backend.app.models.entities import (
            Customer,
            Incident,
            Product,
            Profile,
            Subscription,
            SupportArticle,
            Ticket,
            Workspace,
        )

        models_to_check = {
            "profiles.json": Profile,
            "customers.json": Customer,
            "subscriptions.json": Subscription,
            "workspaces.json": Workspace,
            "products.json": Product,
            "incidents.json": Incident,
            "tickets.json": Ticket,
            "support_articles": SupportArticle,
        }
        expected_counts = {
            "profiles.json": 3,
            "customers.json": 8,
            "subscriptions.json": 8,
            "workspaces.json": 7,
            "products.json": 5,
            "incidents.json": 2,
            "tickets.json": 13,
            "ticket_messages.json": 13,
            "knowledge_base": 15,
        }

        s = _make_session(tmp_path / "bootstrapped.db")

        # Mock sample_data path to a copy so we don't modify the real one
        data_dir = tmp_path / "sample_data"
        _copy_sample_data(SAMPLE_DATA, data_dir)

        counts = bootstrap_demo_data_sync(s, data_dir)
        s.commit()

        assert counts == expected_counts, f"Counts mismatch: {counts}"

        for name, model in models_to_check.items():
            count = s.query(model).count()
            expected = expected_counts.get(name) or expected_counts.get(name.replace(".json", ""))
            if expected is not None:
                assert count == expected, f"{name}: expected {expected} rows, got {count}"

        # Verify tickets have no category/severity
        from backend.app.schemas.common import TicketStatus

        for t in s.query(Ticket).all():
            assert t.category is None, f"Ticket {t.reference} has non-null category"
            assert t.severity is None, f"Ticket {t.reference} has non-null severity"
            assert t.status == TicketStatus.NEW, f"Ticket {t.reference} status is {t.status}"

        s.close()

    def test_idempotent(self, tmp_path):
        """Running the bootstrap twice does not duplicate rows."""
        data_dir = tmp_path / "sample_data"
        _copy_sample_data(SAMPLE_DATA, data_dir)

        s = _make_session(tmp_path / "idempotent.db")
        bootstrap_demo_data_sync(s, data_dir)
        s.commit()
        counts2 = bootstrap_demo_data_sync(s, data_dir)
        s.commit()
        assert all(v == 0 for v in counts2.values()), (
            f"Second run should insert nothing, got {counts2}"
        )
        s.close()

    def test_articles_written(self, tmp_path):
        """Knowledge-base markdown files produce correct SupportArticle rows."""
        s = _make_session(tmp_path / "kb.db")
        data_dir = tmp_path / "sample_data"
        _copy_sample_data(SAMPLE_DATA, data_dir)

        bootstrap_demo_data_sync(s, data_dir)
        s.commit()

        articles = s.query(SupportArticle).all()
        assert len(articles) == 15
        slugs = {a.slug for a in articles}
        assert "password-reset-guide" in slugs
        assert "mfa-recovery" in slugs
        # Trimmed articles
        assert "data-residency" not in slugs
        assert "api-authentication" not in slugs

        s.close()


# ── utilities ──────────────────────────────────────────────────────────


def _copy_sample_data(src: Path, dst: Path):
    """Copy sample_data to a temp dir for isolated tests."""
    import shutil

    shutil.copytree(src, dst, dirs_exist_ok=True)

    # Remove DB files if the copy pulled any
    for f in dst.rglob("*.db"):
        f.unlink()
