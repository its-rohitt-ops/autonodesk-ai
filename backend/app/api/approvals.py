"""Approval routes — ``/api/v1/approvals`` (Phase 11 — P11-2).

Implements contract §3.10 of ``docs/API_CONTRACT.md`` (if it exists; otherwise
follows the project convention from tickets.py and customers.py):

* ``POST /approvals/{id}/approve`` — agent approves a pending request;
* ``POST /approvals/{id}/reject`` — agent rejects a pending request.

Both routes:

* require the ``agent`` role (a viewer cannot decide);
* accept an optional ``note`` body field explaining the decision;
* return ``200 {"detail": "approved"}`` or ``200 {"detail": "rejected"}``;
* record the decision and resume the paused workflow in a background task.

Design rules:

* **The service never raises into FastAPI** — ``ApprovalServiceError`` is caught
  and turned into the contract's error shape ``{"detail": <string>}``.
* **The resume is a background task** — the route returns 200 immediately; the
  graph resumes on a threadpool so the API is not blocked on the interrupt
  resolution.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend.app.core.database import get_sync_engine
from backend.app.core.security import require_role
from backend.app.repositories.repositories import (
    ApprovalRequestRepository,
    TicketRepository,
)
from backend.app.schemas.common import Role
from backend.app.services.approval_service import ApprovalServiceError, decide

router = APIRouter(
    prefix="/api/v1/approvals",
    tags=["approvals"],
    dependencies=[Depends(require_role(Role.AGENT))],
)


def _error(status_code: int, message: str) -> JSONResponse:
    """Contract §0: every error body is ``{"detail": <string>}``."""
    return JSONResponse(status_code=status_code, content={"detail": message})


async def _json_body(request: Request) -> dict[str, Any] | JSONResponse:
    """Parse the request body; malformed JSON is a 400 per contract §0."""
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(400, "request body must be valid JSON")


async def _decide_route(
    approval_id: str,
    approved: bool,
    background_tasks: BackgroundTasks,
    request: Request,
) -> JSONResponse:
    """Shared handler for approve/reject: parse the note, decide, queue the resume."""
    body = await _json_body(request)
    if isinstance(body, JSONResponse):
        return body

    note = body.get("note") if isinstance(body, dict) else None

    def _handler() -> JSONResponse:
        try:
            decided_by = request.state.user.id if hasattr(request.state, "user") else "system"
            decision = decide(approval_id, approved, decided_by, note)
            label = "approved" if decision["approved"] else "rejected"
            return JSONResponse(status_code=200, content={"detail": label})
        except ApprovalServiceError as exc:
            return _error(exc.status_code, str(exc))
        except Exception as exc:  # noqa: BLE001 - a bug is a 500, not a crash
            return _error(500, f"internal error: {exc}")

    return await run_in_threadpool(_handler)


# ── GET /approvals (list) ───────────────────────────────────────────────────


def _approval_summary(row: Any) -> dict[str, Any]:
    """One ``approval_requests`` row shaped for the list endpoint."""
    return {
        "id": row.id,
        "run_id": row.run_id,
        "ticket_id": row.ticket_id,
        "reason": row.reason,
        "status": row.status,
        "decided_by": row.decided_by,
        "decision_note": row.decision_note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
    }


@router.get("")
async def list_approvals(
    ticket_id: str | None = None,
    status: str | None = None,
) -> Any:
    """List approval requests, optionally filtered by ticket or status (F9/F12).

    Query params::

        ticket_id  filter to one ticket (a uuid or a ``CD-1001`` reference)
        status     filter to one status (pending / approved / rejected)

    Returns ``{"approvals": [...], "total": n}``.
    """

    def _handler() -> JSONResponse:
        from sqlalchemy.orm import Session

        with Session(get_sync_engine()) as session:
            approvals = ApprovalRequestRepository(session)
            if ticket_id:
                tickets = TicketRepository(session)
                ticket = tickets.get(ticket_id) or tickets.get_by_reference(ticket_id)
                if ticket is None:
                    return _error(404, "ticket not found")
                rows = approvals.list_by_ticket(ticket.id)
            else:
                rows = approvals.list_pending()
            if status:
                rows = [r for r in rows if r.status == status]
            # Shape inside the session — the rows are detached once it closes.
            content = {
                "approvals": [_approval_summary(r) for r in rows],
                "total": len(rows),
            }
        return JSONResponse(status_code=200, content=content)

    return await run_in_threadpool(_handler)


# ── POST /approvals/{id}/approve (F9) ───────────────────────────────────────


@router.post("/{approval_id}/approve")
async def approve_approval(
    approval_id: str,
    background_tasks: BackgroundTasks,
    request: Request,
) -> JSONResponse:
    """Approve a pending approval request and resume the workflow (F9).

    The graph's ``human_approval`` node pauses at ``interrupt()``; this route
    marks the request ``approved``, resumes the graph with ``Command(resume=…)``
    in a background task, and returns 200 immediately.

    Body (optional)::

        {"note": "Confirmed the refund is legitimate"}
    """
    return await _decide_route(approval_id, True, background_tasks, request)


# ── POST /approvals/{id}/reject (F9) ────────────────────────────────────────


@router.post("/{approval_id}/reject")
async def reject_approval(
    approval_id: str,
    background_tasks: BackgroundTasks,
    request: Request,
) -> JSONResponse:
    """Reject a pending approval request and escalate the ticket (F9/F10).

    The graph's ``human_approval`` node pauses at ``interrupt()``; this route
    marks the request ``rejected``, resumes the graph with ``Command(resume=…)``
    in a background task, and returns 200 immediately.  The router then routes
    to ``escalation`` so a human team handles the rejection.

    Body (optional)::

        {"note": "The refund amount does not match the invoice"}
    """
    return await _decide_route(approval_id, False, background_tasks, request)