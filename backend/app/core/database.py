"""Database stub for Phase 1.

Phase 2 will replace this with the full SQLAlchemy async engine, session factory,
and ``create_tables()`` / ``bootstrap_demo_data()`` functions.

For now, it provides a minimal ``create_tables()`` that creates the ``data/``
directory and a ``database stub`` log line so the lifespan in ``main.py`` works.
"""

from __future__ import annotations

import logging
from pathlib import Path

from backend.app.core.config import get_settings

logger = logging.getLogger(__name__)


async def create_tables() -> None:
    """Placeholder for Phase 2 — creates data directory and logs a stub message.

    In Phase 2 this will run ``Base.metadata.create_all(bind=engine)`` against
    the async SQLAlchemy engine.
    """
    settings = get_settings()
    data_dir = Path("./data")
    data_dir.mkdir(parents=True, exist_ok=True)
    logger.info(
        "Database stub: tables not yet created (Phase 2 will add SQLAlchemy)",
        extra={"database_url": settings.DATABASE_URL},
    )


async def check_database_health() -> bool:
    """Return True if the database is reachable.

    Phase 1 stub: always returns True (no I/O).
    """
    return True