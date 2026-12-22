"""CloudDesk Support — FastAPI application entry point.

Phase 1: settings, JSON logging, request-id middleware, and health routes.
Later phases add middleware, routers, lifespan bootstrap, and the LangGraph workflow.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.core.config import get_settings
from backend.app.core.health import collect_checks, is_ready
from backend.app.core.logging import setup_logging
from backend.app.middleware import AuditMiddleware, RateLimitMiddleware, RequestIdMiddleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup and shutdown."""
    settings = get_settings()

    # 1. Configure structured JSON logging
    setup_logging(level=settings.LOG_LEVEL, fmt=settings.LOG_FORMAT)

    # 2. Initialise database: create tables, then load demo data when empty
    from backend.app.core.database import bootstrap_demo_data, create_tables

    await create_tables()
    await bootstrap_demo_data()

    # 3. Index the knowledge base when the vector store is empty (P5-4).
    #    A real (Qdrant) collection that already holds chunks is untouched;
    #    a broken KB degrades search to "no results", it never stops boot.
    from backend.app.services.knowledge_service import bootstrap_knowledge_base

    bootstrap_knowledge_base()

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

    # ``dispose_engine`` awaits the engine's real disposal (closing pooled
    # connections) and clears the module singleton, so the next boot never
    # inherits a dead pool.
    from backend.app.core.database import dispose_engine

    await dispose_engine()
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

# ── Inbound middleware ────────────────────────────────────────────────
# Order (outermost last): CORS → RequestId → RateLimit → Audit.
# These are applied in reverse order: last added is outermost.

app.add_middleware(AuditMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(RequestIdMiddleware)

# ── Routers (Phase 3: auth · Phase 4: tickets, customers · Phase 5: knowledge) ──

from backend.app.api.approvals import router as approvals_router
from backend.app.api.auth import router as auth_router
from backend.app.api.customers import router as customers_router
from backend.app.api.knowledge import router as knowledge_router
from backend.app.api.tickets import router as tickets_router

app.include_router(auth_router)
app.include_router(tickets_router)
app.include_router(customers_router)
app.include_router(knowledge_router)
app.include_router(approvals_router)


# ── Health routes (Phase 1) ──────────────────────────────────────────────


@app.get("/health")
async def health() -> dict:
    """Basic health check — always 200 if the process is alive."""
    s = get_settings()
    return {
        "status": "ok",
        "service": "clouddesk-support-api",
        "version": "0.1.0",
        "environment": s.ENVIRONMENT,
    }


@app.get("/health/live")
async def health_live() -> dict:
    """Liveness probe — no I/O, used by container orchestrators."""
    return {"status": "alive"}


@app.get("/health/ready")
async def health_ready() -> dict:
    """Readiness probe — checks dependencies (configuration-level in Phase 1)."""
    settings = get_settings()
    checks = collect_checks(settings)
    overall = "ready" if is_ready(checks) else "degraded"
    status_code = 200 if overall == "ready" else 503
    return JSONResponse(
        {"status": overall, "checks": checks},
        status_code=status_code,
    )
