"""CloudDesk Support — FastAPI application entry point.

Phase 1: settings, JSON logging, and health routes.
Later phases add middleware, routers, lifespan bootstrap, and the LangGraph workflow.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from backend.app.core.config import get_settings
from backend.app.core.database import check_database_health
from backend.app.core.logging import log_context, setup_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup and shutdown."""
    settings = get_settings()

    # 1. Configure structured JSON logging
    setup_logging(level=settings.LOG_LEVEL, fmt=settings.LOG_FORMAT)

    # 2. Initialise database (stub in Phase 1, full SQLAlchemy in Phase 2)
    from backend.app.core.database import create_tables

    await create_tables()

    logger.info(
        "CloudDesk backend starting",
        extra={
            "environment": settings.ENVIRONMENT,
            "demo_mode": settings.DEMO_MODE,
            "llm_provider": settings.LLM_PROVIDER,
            "vector_store": settings.VECTOR_STORE,
        },
    )

    yield

    # Shutdown
    logger.info("CloudDesk backend shutting down")


app = FastAPI(
    title="CloudDesk Support API",
    description="Autonomous customer support & resolution platform",
    version="0.1.0",
    lifespan=lifespan,
)

# ── CORS ──────────────────────────────────────────────────────────────────

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)


# ── Request-ID middleware (N3) ────────────────────────────────────────────
# Phase 1: minimal inline middleware. Phase 3 will extract this to
# backend/app/middleware/request_id.py with full CORS ordering.

import uuid


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """Assign or echo X-Request-ID on every request/response."""
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))

    with log_context(request_id=request_id):
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


# ── Health routes (Phase 1) ──────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    """Basic health check — always 200 if the process is alive."""
    return {"status": "ok"}


@app.get("/health/live")
async def health_live() -> dict:
    """Liveness probe — no I/O, used by container orchestrators."""
    return {"status": "alive"}


@app.get("/health/ready")
async def health_ready() -> Response:
    """Readiness probe — checks database connectivity (stub in Phase 1)."""
    db_ok = await check_database_health()
    if db_ok:
        return Response(
            content='{"status": "ready"}',
            status_code=200,
            media_type="application/json",
        )
    return Response(
        content='{"status": "degraded"}',
        status_code=503,
        media_type="application/json",
    )