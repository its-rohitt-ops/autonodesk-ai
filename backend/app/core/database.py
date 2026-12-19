"""Database engine, session factory, table creation and demo bootstrap (P2-4).

The demo runtime is SQLite (``DATABASE_URL=sqlite+aiosqlite:///./data/support.db``);
Postgres uses the same models through asyncpg. Tables are created at startup
(``create_tables``) and demo data is loaded only when ``DEMO_MODE=true`` and
the database is empty (see :mod:`backend.app.services.seed_service`).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models.entities import Base, Customer, Ticket

logger = logging.getLogger(__name__)

_engine: Any = None


def get_engine() -> Any:
    """Return the process-wide async engine, creating it on first use."""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(settings.DATABASE_URL, future=True)
    return _engine


async def create_tables() -> None:
    """Create every table from ``Base.metadata`` (idempotent) and ensure ``data/``."""
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    settings = get_settings()
    if settings.DATABASE_URL.startswith("sqlite"):
        Path("./data").mkdir(parents=True, exist_ok=True)
    logger.info("Database tables ensured", extra={"database_url": settings.DATABASE_URL})


async def bootstrap_demo_data() -> None:
    """Load ``sample_data/`` when demo mode is on and the database is empty.

    Never raises for a missing/empty sample directory in production; a broken
    demo install fails loudly because ``DEMO_MODE`` defaults to true only in
    development.
    """
    from backend.app.services.seed_service import bootstrap_demo_data as _load

    engine = get_engine()
    async with AsyncSession(engine) as session:
        counts = await _load(session)
        await session.commit()
        if counts:
            logger.info("Demo data bootstrap complete", extra={"counts": counts})


def is_database_empty(session: Session) -> bool:
    """True when neither customers nor tickets exist (bootstrap precondition)."""
    customers = session.scalar(select(select(Customer).exists()))
    tickets = session.scalar(select(select(Ticket).exists()))
    return not customers and not tickets


__all__ = ["bootstrap_demo_data", "create_tables", "get_engine", "is_database_empty"]
