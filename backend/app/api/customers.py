"""Customer routes — ``/api/v1/customers`` (Phase 4 — P4-3).

Implements contract §4 of ``docs/API_TICKETS_CUSTOMERS.md``:

* every response carries ``X-Request-ID`` — the middleware adds it;
* bodies are validated by hand in the service layer, so a bad query is
  ``400 {"detail": ...}``, never FastAPI's default ``422`` (§0);
* role guards reuse ``require_role`` (P3-1): both routes are **read**,
  so a ``viewer`` is allowed (contract §1 RBAC matrix).

Only two routes, both read-only:

* ``GET  /customers``           — paginated list with optional ``search``
* ``GET  /customers/{id}``      — full detail (subscription, workspace,
  previous tickets, memory notes)
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.app.core.database import get_sync_engine
from backend.app.core.security import require_role
from backend.app.schemas.common import Role
from backend.app.services.customer_service import (
    CustomerServiceError,
    get_customer_detail,
    list_customers,
)

router = APIRouter(
    prefix="/api/v1/customers",
    tags=["customers"],
    dependencies=[Depends(require_role(Role.VIEWER))],
)


# ── Session plumbing ────────────────────────────────────────────────────────
# Same pattern as tickets.py: sync sessions on the dedicated sync engine,
# wrapped with run_in_threadpool so the async route handler doesn't block.


def _session_factory() -> Session:
    return Session(get_sync_engine())


def _error(status_code: int, message: str) -> JSONResponse:
    """Contract §0: every error body is ``{"detail": <string>}``."""
    return JSONResponse(status_code=status_code, content={"detail": message})


# ── GET /customers (list) ──────────────────────────────────────────────────


@router.get("")
async def list_customers_route(
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> Any:
    """Paged customer list with optional ``search`` (contract §4.1).

    ``search`` is a case-insensitive ``LOWER LIKE`` on name, email or company.
    ``page``/``page_size`` are clamped (``page_size`` capped at 100).
    ``total`` is the filtered count before pagination.
    """
    return await run_in_threadpool(
        _list_sync, search, page, page_size
    )


def _list_sync(
    search: str | None,
    page: int,
    page_size: int,
) -> JSONResponse:
    try:
        with _session_factory() as session:
            result = list_customers(
                session,
                search=search,
                page=page,
                page_size=page_size,
            )
    except CustomerServiceError as exc:
        return _error(exc.status_code, exc.message)
    return JSONResponse(status_code=200, content=result)


# ── GET /customers/{customer_id} (detail) ──────────────────────────────────


@router.get("/{customer_id}")
async def get_customer_route(customer_id: str) -> Any:
    """Customer detail: subscription, workspace, previous tickets, memory notes
    (contract §4.2).  ``404 {"detail":"customer not found"}``."""
    return await run_in_threadpool(_get_sync, customer_id)


def _get_sync(customer_id: str) -> JSONResponse:
    with _session_factory() as session:
        try:
            detail = get_customer_detail(session, customer_id)
        except CustomerServiceError as exc:
            return _error(exc.status_code, exc.message)
    return JSONResponse(status_code=200, content=detail)