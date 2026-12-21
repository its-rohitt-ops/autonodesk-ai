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

from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.app.core.config import get_settings
from backend.app.models.entities import Base, Customer, Ticket

logger = logging.getLogger(__name__)

_engine: Any = None
_sync_engine: Any = None


def get_engine() -> Any:
    """Return the process-wide async engine, creating it on first use."""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(settings.DATABASE_URL, future=True)
    return _engine


def reset_engine() -> None:
    """Drop the process-wide async engine (and dispose it if alive).

    The test lifecycle swaps ``DATABASE_URL`` per test, so the cached engine
    must not outlive one test — see ``backend/tests/conftest.py``.

    ``AsyncEngine.dispose`` is a coroutine, and this function is synchronous
    (called from sync test teardown).  Rather than leave the coroutine
    un-awaited — which emits ``RuntimeWarning: coroutine never awaited`` and
    leaks the pool — the coroutine is closed here.  Closing does not run the
    disposal, so use :func:`dispose_engine` from async code (the application
    lifespan) where the connections can actually be closed.
    """
    global _engine
    engine, _engine = _engine, None
    if engine is not None:
        _close_disposal(engine)


async def dispose_engine() -> None:
    """Dispose the process-wide async engine properly, then drop the reference.

    Awaited form of :func:`reset_engine` for async callers: it actually closes
    the pooled connections instead of closing the disposal coroutine.  The
    application lifespan uses this on shutdown.
    """
    global _engine
    engine, _engine = _engine, None
    if engine is not None:
        await engine.dispose()


def _close_disposal(engine: Any) -> None:
    """Close the coroutine returned by ``engine.dispose`` (sync contexts only)."""
    result = engine.dispose()
    if hasattr(result, "__await__"):
        result.close()


def reset_sync_engine() -> None:
    """Drop the process-wide sync engine (and dispose it if alive).

    The test lifecycle swaps ``DATABASE_URL`` per test, so the cached engine
    must not outlive one test — see ``backend/tests/conftest.py``.
    """
    global _sync_engine
    if _sync_engine is not None:
        _sync_engine.dispose()
        _sync_engine = None


def get_sync_engine() -> Any:
    """Return the process-wide sync engine, creating it on first use.

    Routes that run synchronous business logic (Phase 4 ticket service and
    repositories) call ``run_in_threadpool`` around a sync session on this
    engine.  ``engine.sync_engine`` on an ``AsyncEngine`` does **not** work
    inside an ``async def`` route: the greenlet-based sync IO raises
    ``MissingGreenlet``.  For ``sqlite+aiosqlite://`` URLs the ``sqlite+aiosqlite``
    driver suffix is stripped; Postgres URLs are identical for both dialects.
    """
    global _sync_engine
    if _sync_engine is None:
        url = get_settings().DATABASE_URL
        if url.startswith("sqlite+aiosqlite"):
            url = url.replace("sqlite+aiosqlite", "sqlite", 1)
        _sync_engine = create_engine(url, future=True)
    return _sync_engine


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

    The seed loader (:func:`~backend.app.services.seed_service.bootstrap_demo_data_sync`)
    is **synchronous** — it needs ``session.scalar``, ``session.get`` and
    ``session.flush`` on a plain ``Session``.  It therefore runs on
    :func:`get_sync_engine` inside a worker thread: the same engine the ticket
    routes already use through ``run_in_threadpool``, so no greenlet-based
    ``MissingGreenlet`` can be raised and the event loop is not blocked.

    Passing an ``AsyncSession`` here (the earlier behaviour) silently seeded
    nothing: ``AsyncSession.scalar`` returns a coroutine, so the emptiness
    check inside ``should_bootstrap`` never awaited it and always looked
    satisfied — every demo table stayed empty and the API answered
    "Profile not found or inactive".

    Idempotency is unchanged: the bootstrap still runs only when
    ``DEMO_MODE`` is on and no customers or tickets exist, and
    ``_insert`` still skips rows whose primary key is present.  Never raises
    for a missing/empty sample directory in production; a broken demo install
    fails loudly because ``DEMO_MODE`` defaults to true only in development.
    """
    from backend.app.services.seed_service import bootstrap_demo_data_sync

    settings = get_settings()
    if not settings.DEMO_MODE:
        return

    def _seed() -> dict[str, int]:
        data_dir = Path(settings.SAMPLE_DATA_DIR)
        with Session(get_sync_engine()) as session:
            if not is_database_empty(session):
                return {}
            counts = bootstrap_demo_data_sync(session, data_dir)
            session.commit()
            return counts

    counts = await run_in_threadpool(_seed)
    if counts:
        logger.info("Demo data bootstrap complete", extra={"counts": counts})


def is_database_empty(session: Session) -> bool:
    """True when neither customers nor tickets exist (bootstrap precondition)."""
    customers = session.scalar(select(select(Customer).exists()))
    tickets = session.scalar(select(select(Ticket).exists()))
    return not customers and not tickets


__all__ = [
    "bootstrap_demo_data",
    "create_tables",
    "dispose_engine",
    "get_engine",
    "get_sync_engine",
    "is_database_empty",
    "reset_engine",
    "reset_sync_engine",
]
