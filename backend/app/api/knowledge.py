"""Knowledge routes — ``/api/v1/knowledge`` (Phase 5 — P5-4).

Contract §Knowledge base (docs/API_CONTRACT.md):

* ``POST /knowledge/search`` body ``{ query, top_k?: 5,
  mode?: "hybrid"|"semantic"|"keyword" }`` →
  ``{ results: Evidence[], mode, took_ms }`` — any authenticated role
  (≥ viewer).
* ``POST /knowledge/reindex`` (admin) → ``{ indexed: number }`` —
  recreates the collection from ``sample_data/knowledge_base``.

The article list/detail routes (``GET /knowledge/articles``) stay a
Phase 6+ item: they read the ``support_articles`` table, not the vector
store, and belong with the article-curation work.

Role enforcement follows the tickets router: ``require_role`` raises its
long 403 sentence; ``_guard`` rewrites only that case to the contract's
short ``{"detail": "insufficient role"}`` and leaves every other status
untouched.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.app.core.security import require_role
from backend.app.schemas.common import Role
from backend.app.services.knowledge_service import (
    KnowledgeServiceError,
    reindex_knowledge,
    search_knowledge,
)

router = APIRouter(
    prefix="/api/v1/knowledge",
    tags=["knowledge"],
    dependencies=[Depends(require_role(Role.VIEWER))],
)


# ── Helpers ─────────────────────────────────────────────────────────────────


def _error(status_code: int, message: str) -> JSONResponse:
    """Contract §0: every error body is ``{"detail": <string>}``."""
    return JSONResponse(status_code=status_code, content={"detail": message})


async def _json_body(request: Request) -> Any:
    """Parse the request body; malformed JSON is a 400 per contract §0."""
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(400, "request body must be valid JSON")


async def _guard(request: Request, minimum: Role) -> JSONResponse | None:
    """Return a short-detail 403 when the role is below ``minimum``.

    ``require_role`` raises its own long 403 sentence; the contract's demo
    script expects ``{"detail": "insufficient role"}``, so only that case
    is rewritten here.  ``None`` means the caller passed the check.
    """
    try:
        await require_role(minimum)(request)
    except HTTPException as exc:
        if exc.status_code == 403:
            return _error(403, "insufficient role")
        raise
    return None


# ── POST /knowledge/search (F5) ─────────────────────────────────────────────


@router.post("/search")
async def search_route(request: Request) -> Any:
    """Hybrid/semantic/keyword retrieval over the indexed knowledge base.

    200 ``{ results: Evidence[], mode, took_ms }``; 400 on a blank
    ``query``, a non-positive/oversize ``top_k``, an unknown ``mode`` or
    malformed JSON.  Results are one-per-article evidence records in the
    CLAUDE.md §8 shape.
    """
    body = await _json_body(request)
    if isinstance(body, JSONResponse):
        return body

    query = body.get("query", "")
    top_k = body.get("top_k", None)
    mode = body.get("mode", "hybrid")

    if not isinstance(query, str):
        return _error(400, "query must be a string")
    if top_k is not None and not isinstance(top_k, int):
        return _error(400, "top_k must be an integer")
    if not isinstance(mode, str):
        return _error(400, "mode must be a string")

    try:
        result = search_knowledge(query, top_k=top_k, mode=mode)
    except KnowledgeServiceError as exc:
        return _error(exc.status_code, exc.message)

    return JSONResponse(status_code=200, content=result)


# ── POST /knowledge/reindex (admin) ─────────────────────────────────────────


@router.post("/reindex")
async def reindex_route(request: Request) -> Any:
    """Recreate the vector collection from ``sample_data/knowledge_base``.

    Admin-only (403 ``{"detail": "insufficient role"}`` for agent/viewer).
    200 ``{ indexed: number }``; 502 when the knowledge base or the store
    configuration is broken.
    """
    denied = await _guard(request, Role.ADMIN)
    if denied is not None:
        return denied

    try:
        indexed = reindex_knowledge()
    except KnowledgeServiceError as exc:
        return _error(exc.status_code, exc.message)

    return JSONResponse(status_code=200, content={"indexed": indexed})