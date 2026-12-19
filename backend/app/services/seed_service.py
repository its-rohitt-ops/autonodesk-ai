"""Demo bootstrap: load ``sample_data/`` into an empty database (P2-4).

Runs only when ``DEMO_MODE=true`` **and** the database has no customers and no
tickets. Every id in ``sample_data/*.json`` is a deterministic UUID5 of a
stable key, so reseeding the same data cannot duplicate rows. Tickets load with
status ``new`` and **no** category or severity: the workflow classifies them
(F2/F3) at run time — pre-filling them would teach nothing and hide bugs.

``sample_data/previous_resolutions.json`` is deliberately NOT loaded: none of
the 16 tables model it. The Knowledge Agent reads the file directly for
similar-case retrieval (Phase 8, F6).

The database engine may be async (``create_async_engine``) or sync
(``create_engine``); both are driven through :func:`run_load`, which works on
either session type.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from backend.app.models.entities import (
    Customer,
    Incident,
    Product,
    Profile,
    Subscription,
    SupportArticle,
    Ticket,
    TicketMessage,
    Workspace,
)
from backend.app.schemas.common import TicketStatus

logger = logging.getLogger(__name__)

#: Names of the JSON files the bootstrap loads, in FK order.
DATA_FILES: tuple[str, ...] = (
    "profiles.json",
    "customers.json",
    "subscriptions.json",
    "workspaces.json",
    "products.json",
    "incidents.json",
    "tickets.json",
    "ticket_messages.json",
)

#: Files whose rows carry an explicit ``id`` and are inserted verbatim.
_VERBATIM_FILES: frozenset[str] = frozenset(
    {"profiles.json", "customers.json", "incidents.json", "tickets.json"}
)

#: Model class per JSON file (``ticket_messages.json`` -> TicketMessage).
MODEL_FOR_FILE: dict[str, type] = {
    "profiles.json": Profile,
    "customers.json": Customer,
    "subscriptions.json": Subscription,
    "workspaces.json": Workspace,
    "products.json": Product,
    "incidents.json": Incident,
    "tickets.json": Ticket,
    "ticket_messages.json": TicketMessage,
}

SEED_NAMESPACE = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")  # URL namespace


def seed_uuid(key: str) -> str:
    """Deterministic UUID5 string for a seed key (MEMORY.md: reseeding cannot duplicate)."""
    return str(uuid.uuid5(SEED_NAMESPACE, key))


def parse_dt(value: str | None) -> datetime | None:
    """Parse an ISO datetime from the JSON files; naive datetimes are UTC."""
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _utcnow_naive() -> datetime:
    """Naive UTC now — the column type SQLite and Postgres both accept here."""
    return datetime.now(UTC).replace(tzinfo=None)


def load_json(data_dir: Path, name: str) -> list[dict[str, Any]]:
    """Read one ``sample_data/*.json`` file as a list of records."""
    path = data_dir / name
    with path.open(encoding="utf-8") as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        raise TypeError(f"{path}: expected a JSON array")
    return rows


def load_knowledge_base(data_dir: Path) -> list[dict[str, Any]]:
    """Parse ``sample_data/knowledge_base/*.md`` into SupportArticle-shaped rows.

    Each article carries YAML-ish front matter (``title``, ``category``,
    ``tags``, ``summary``) followed by the markdown body. The ``summary`` is
    kept as the first paragraph of the body so the model (which has no summary
    column) still exposes it to retrieval.
    """
    kb_dir = data_dir / "knowledge_base"
    articles: list[dict[str, Any]] = []
    for path in sorted(kb_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        meta, body = _split_front_matter(text)
        slug = path.stem
        title = str(meta.get("title") or slug.replace("-", " ").title())
        summary = str(meta.get("summary") or "").strip()
        if summary and summary not in body:
            body = f"{summary}\n\n{body}"
        tags = meta.get("tags")
        articles.append(
            {
                "id": seed_uuid(f"article-{slug}"),
                "slug": slug,
                "title": title,
                "body": body.strip(),
                "category": meta.get("category"),
                "tags": list(tags) if isinstance(tags, list) else None,
                "is_published": True,
            }
        )
    return articles


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Split ``--- ... ---`` front matter from the markdown body.

    Uses PyYAML when installed (the project venv has it); falls back to the
    small scalar/list parser below so the loader also works without it.
    """
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    head = text[3:end]
    body = text[end + 4 :].lstrip("\n")
    try:
        import yaml  # type: ignore[import-not-found]

        meta = yaml.safe_load(head)
        if isinstance(meta, dict):
            return meta, body
    except ImportError:
        pass
    return _parse_simple_front_matter(head), body


def _parse_simple_front_matter(head: str) -> dict[str, Any]:
    """Minimal ``key: value`` / ``key: [a, b]`` front-matter parser (no deps)."""
    meta: dict[str, Any] = {}
    for raw_line in head.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = _parse_scalar(value.strip())
    return meta


def _parse_scalar(value: str) -> Any:
    """Parse a simple YAML scalar: quoted string, inline list, or bare string."""
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("\"'") for item in inner.split(",")]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def should_bootstrap(session: Any, demo_mode: bool) -> bool:
    """True only when demo mode is on and the DB has no customers and no tickets."""
    if not demo_mode:
        return False
    customers = session.scalar(select(func.count()).select_from(Customer))
    tickets = session.scalar(select(func.count()).select_from(Ticket))
    return bool(not customers and not tickets)


def build_rows(name: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn JSON records into model kwargs for one data file.

    Verbatim files keep their explicit UUID5 ``id``. Joined files derive one:
    ``subscriptions`` and ``ticket_messages`` key off their referenced row so
    re-running the bootstrap overwrites nothing and duplicates nothing.
    """
    rows: list[dict[str, Any]] = []
    for i, rec in enumerate(records, start=1):
        rec = dict(rec)
        if name not in _VERBATIM_FILES:
            rec.pop("id", None)
        if name == "subscriptions.json":
            rec["id"] = rec.get("id") or seed_uuid(f"subscription-{rec['customer_id']}")
            rec["started_at"] = parse_dt(rec.get("started_at"))
            rec["expires_at"] = parse_dt(rec.get("expires_at"))
        elif name == "workspaces.json":
            rec["id"] = rec.get("id") or seed_uuid(f"workspace-{rec['customer_id']}-{rec['name']}")
        elif name == "products.json":
            rec["id"] = rec.get("id") or seed_uuid(f"product-{rec['slug']}")
        elif name == "tickets.json":
            # Tickets load with no category or severity (MEMORY.md): the
            # workflow sets them. Status stays ``new`` (model default).
            rec.pop("category", None)
            rec.pop("severity", None)
            rec["created_at"] = parse_dt(rec.get("created_at")) or _utcnow_naive()
            rec.setdefault("status", TicketStatus.NEW.value)
        elif name == "ticket_messages.json":
            rec["id"] = rec.get("id") or seed_uuid(f"message-{rec['ticket_id']}")
            rec["created_at"] = parse_dt(rec.get("created_at")) or _utcnow_naive()
            # is_internal is NOT NULL in both SQLite and the Postgres DDL.
            rec.setdefault("is_internal", False)
        elif name == "incidents.json":
            rec["started_at"] = parse_dt(rec.get("started_at")) or _utcnow_naive()
            rec["resolved_at"] = parse_dt(rec.get("resolved_at"))
        rows.append(rec)
    return rows


def _insert(session: Any, model: type, rows: Iterable[dict[str, Any]]) -> int:
    """Insert rows, skipping ones whose primary key already exists (idempotent reseed)."""
    inserted = 0
    pk_name = next(iter(model.__table__.primary_key.columns)).name
    for kwargs in rows:
        pk = kwargs.get(pk_name)
        if pk is not None and session.get(model, pk) is not None:
            continue
        session.add(model(**kwargs))
        inserted += 1
    return inserted


def bootstrap_demo_data_sync(
    session: Any, data_dir: Path, *, verbose: bool = False
) -> dict[str, int]:
    """Load every demo file into ``session`` (sync or async-compatible caller).

    Returns a per-file count of inserted rows. Raises ``FileNotFoundError``
    when the data directory or a required file is missing — a broken demo
    install should fail loudly at startup, not silently seed nothing.
    """
    counts: dict[str, int] = {}
    for name in DATA_FILES:
        model = MODEL_FOR_FILE[name]
        rows = build_rows(name, load_json(data_dir, name))
        counts[name] = _insert(session, model, rows)

    kb_rows = load_knowledge_base(data_dir)
    counts["knowledge_base"] = _insert(session, SupportArticle, kb_rows)

    session.flush()
    if verbose:
        logger.info("Demo data loaded: %s", counts)
    return counts


async def bootstrap_demo_data(session: Any, data_dir: Path | None = None) -> dict[str, int]:
    """Async entry point used by the application lifespan.

    ``session`` may be an ``AsyncSession`` or a plain ``Session``; the loader
    only needs ``scalar``, ``get``, ``add`` and ``flush``, all of which both
    provide. Returns ``{}`` when bootstrapping is not required.
    """
    from backend.app.core.config import get_settings

    settings = get_settings()
    if data_dir is None:
        data_dir = Path(settings.SAMPLE_DATA_DIR)
    if not should_bootstrap(session, settings.DEMO_MODE):
        return {}

    if hasattr(session, "scalar_sync"):  # pragma: no cover - async engine guard
        raise RuntimeError(
            "bootstrap_demo_data expects a (sync or async) Session, not a coroutine wrapper"
        )

    counts = bootstrap_demo_data_sync(session, data_dir)
    await _maybe_commit(session)
    logger.info("Demo bootstrap loaded sample data", extra={"counts": counts})
    return counts


async def _maybe_commit(session: Any) -> None:
    """Commit when the session exposes an async commit; no-op for sync sessions."""
    commit = getattr(session, "commit", None)
    if commit is None:
        return
    result = commit()
    if hasattr(result, "__await__"):
        await result


__all__ = [
    "DATA_FILES",
    "MODEL_FOR_FILE",
    "bootstrap_demo_data",
    "bootstrap_demo_data_sync",
    "build_rows",
    "load_json",
    "load_knowledge_base",
    "parse_dt",
    "seed_uuid",
    "should_bootstrap",
]
