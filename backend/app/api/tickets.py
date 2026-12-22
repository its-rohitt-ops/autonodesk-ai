"""Ticket routes — ``/api/v1/tickets`` (Phase 4 — P4-2).

Implements contract §3 of ``docs/API_TICKETS_CUSTOMERS.md``:

* every response carries ``X-Request-ID`` — the middleware adds it;
* bodies are validated by hand in the service layer, so a bad enum or blank
  string is ``400 {"detail": ...}``, never FastAPI's default ``422`` (§0);
* role guards reuse ``require_role`` (P3-1): every route needs at least
  ``agent`` except ``GET /tickets`` and ``GET /tickets/{id}`` /
  ``GET /tickets/{id}/workflow`` / ``GET /tickets/{id}/events``, which accept
  ``viewer``;
* ``{id}`` in the path is a uuid **or** a ``CD-1001`` reference (§3.3) — the
  service resolves both.

Role enforcement note: ``require_role`` raises ``HTTPException`` with a long
sentence for 403; the contract's demo script expects ``{"detail":
"insufficient role"}`` (§6).  ``_guard`` re-raises that case with the short
detail and leaves every other status untouched.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from backend.app.core.database import get_sync_engine
from backend.app.core.security import require_role
from backend.app.models.entities import Profile
from backend.app.schemas.common import Category, Role, Severity, TicketStatus
from backend.app.services.workflow_service import run_workflow_background
from backend.app.services.ticket_service import (
    TicketServiceError,
    add_reply,
    build_escalation_summary,
    build_ticket_message,
    create_ticket,
    escalate_ticket,
    get_ticket,
    get_ticket_detail,
    get_workflow_events,
    get_workflow_state,
    list_tickets,
    patch_ticket,
    request_info,
    start_run,
)

router = APIRouter(
    prefix="/api/v1/tickets",
    tags=["tickets"],
    dependencies=[Depends(require_role(Role.VIEWER))],
)


# ── Session plumbing ────────────────────────────────────────────────────────
# The business logic in ``ticket_service`` is synchronous (sync Session +
# repositories).  ``AsyncEngine.sync_engine`` raises ``MissingGreenlet`` inside
# an ``async def`` route, so routes wrap one sync handler per request with
# ``run_in_threadpool`` and open sessions on the dedicated sync engine from
# ``core.database.get_sync_engine()``.


def _session_factory() -> Session:
    return Session(get_sync_engine())


def _error(status_code: int, message: str) -> JSONResponse:
    """Contract §0: every error body is ``{"detail": <string>}``."""
    return JSONResponse(status_code=status_code, content={"detail": message})


async def _json_body(request: Request) -> Any:
    """Parse the request body; malformed JSON is a 400 per contract §0."""
    try:
        return await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(400, "request body must be valid JSON")


def _is_json_error(response: Any) -> bool:
    return isinstance(response, JSONResponse) and response.status_code == 400


# ── POST /tickets (F1) ──────────────────────────────────────────────────────


@router.post("", status_code=201)
async def create_ticket_route(request: Request) -> Any:
    """Create a ticket from an email/chat/web/API payload.

    201 with the created ``TicketDetail``; does **not** start the workflow.
    400 on a blank/oversize subject or body, an unknown ``channel`` or a
    workspace that is not the customer's; 404 on an unknown ``customer_id``.
    403 ``{"detail":"insufficient role"}`` for a viewer.
    """
    profile = await _agent(request)
    if isinstance(profile, JSONResponse):
        return profile

    body = await _json_body(request)
    if _is_json_error(body):
        return body
    return await run_in_threadpool(_create_sync, body)


def _create_sync(body: Any) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = create_ticket(session, body)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        detail = get_ticket_detail(session, ticket)
    return JSONResponse(status_code=201, content=detail)


# ── GET /tickets (queue) ────────────────────────────────────────────────────


@router.get("")
async def list_tickets_route(
    request: Request,
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    customer_id: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> Any:
    """Paged ticket queue with filters and ``search`` (contract §3.1).

    An unknown enum filter value is ``400``; ``page``/``page_size`` are clamped
    (``page_size`` capped at 100).  ``total`` is the filtered count before
    pagination.
    """
    allowed = {
        "status": (status, TicketStatus, "'status'"),
        "severity": (severity, Severity, "'severity'"),
        "category": (category, Category, "'category'"),
    }
    for value, enum, label in allowed.values():
        if value is not None and value not in {member.value for member in enum}:
            names = ", ".join(member.value for member in enum)
            return _error(400, f"{label} must be one of: {names}")

    return await run_in_threadpool(
        _list_sync, status, severity, category, customer_id, search, page, page_size
    )


def _list_sync(
    status: str | None,
    severity: str | None,
    category: str | None,
    customer_id: str | None,
    search: str | None,
    page: int,
    page_size: int,
) -> JSONResponse:
    try:
        with _session_factory() as session:
            result = list_tickets(
                session,
                status=status,
                severity=severity,
                category=category,
                customer_id=customer_id,
                search=search,
                page=page,
                page_size=page_size,
            )
    except TicketServiceError as exc:
        return _error(exc.status_code, exc.message)
    return JSONResponse(status_code=200, content=result)


# ── GET /tickets/{ticket_id} ────────────────────────────────────────────────


@router.get("/{ticket_id}")
async def get_ticket_route(ticket_id: str) -> Any:
    """Ticket detail: messages (internal included), customer, subscription,
    workspace, history, workflow state, resolution actions, escalation,
    incident (contract §3.3).  ``404 {"detail":"ticket not found"}``."""
    return await run_in_threadpool(_get_sync, ticket_id)


def _get_sync(ticket_id: str) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        detail = get_ticket_detail(session, ticket)
    return JSONResponse(status_code=200, content=detail)


# ── PATCH /tickets/{ticket_id} ──────────────────────────────────────────────


@router.patch("/{ticket_id}")
async def patch_ticket_route(request: Request, ticket_id: str) -> Any:
    """Update ``status`` / ``severity`` / ``assigned_to`` (agent+).

    409 when the ticket is resolved or closed — reopening is a workflow
    action, not an API call.  400 on an empty object or a bad enum.
    """
    profile = await _agent(request)
    if isinstance(profile, JSONResponse):
        return profile

    body = await _json_body(request)
    if _is_json_error(body):
        return body
    return await run_in_threadpool(_patch_sync, ticket_id, body)


def _patch_sync(ticket_id: str, body: Any) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        try:
            updated = patch_ticket(session, ticket, body)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        detail = get_ticket_detail(session, updated)
    return JSONResponse(status_code=200, content=detail)


# ── POST /tickets/{ticket_id}/reply ─────────────────────────────────────────


@router.post("/{ticket_id}/reply")
async def reply_route(request: Request, ticket_id: str) -> Any:
    """Agent's final/edited reply (F12); does not run the workflow.

    400 on a blank/oversize ``body``; 201 with the created ``TicketMessage``.
    """
    profile = await _agent(request)
    if isinstance(profile, JSONResponse):
        return profile

    body = await _json_body(request)
    if _is_json_error(body):
        return body
    return await run_in_threadpool(_reply_sync, ticket_id, body, profile.id)


def _reply_sync(ticket_id: str, body: Any, actor_id: str) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        try:
            message = add_reply(session, ticket, body, actor_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        payload = build_ticket_message(session, message, ticket)
    return JSONResponse(status_code=201, content=payload)


# ── POST /tickets/{ticket_id}/request-info ──────────────────────────────────


@router.post("/{ticket_id}/request-info")
async def request_info_route(request: Request, ticket_id: str) -> Any:
    """Numbered questions to the customer (agent+); sets
    ``status = "waiting_on_customer"`` in the same transaction (contract §3.6).

    400 on a missing/empty ``questions`` array, a non-string item, or more
    than 10 questions.  201 with ``{message, ticket}``.
    """
    profile = await _agent(request)
    if isinstance(profile, JSONResponse):
        return profile

    body = await _json_body(request)
    if _is_json_error(body):
        return body
    return await run_in_threadpool(_request_info_sync, ticket_id, body)


def _request_info_sync(ticket_id: str, body: Any) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        try:
            message, ticket = request_info(session, ticket, body)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        detail = get_ticket_detail(session, ticket)
        payload = {
            "message": build_ticket_message(session, message, ticket),
            "ticket": detail,
        }
    return JSONResponse(status_code=201, content=payload)


# ── POST /tickets/{ticket_id}/escalate ──────────────────────────────────────


@router.post("/{ticket_id}/escalate")
async def escalate_route(request: Request, ticket_id: str) -> Any:
    """Escalate to ``support-escalations`` (agent+); sets the ticket to
    ``escalated`` (contract §3.7).  400 on a blank ``reason`` or an unknown
    ``priority``; 201 with the created ``Escalation``.
    """
    profile = await _agent(request)
    if isinstance(profile, JSONResponse):
        return profile

    body = await _json_body(request)
    if _is_json_error(body):
        return body
    return await run_in_threadpool(_escalate_sync, ticket_id, body)


def _escalate_sync(ticket_id: str, body: Any) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        try:
            escalation = escalate_ticket(session, ticket, body)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        detail = get_ticket_detail(session, ticket)
        payload = {
            "escalation": build_escalation_summary(escalation, ticket),
            "ticket": detail,
        }
    return JSONResponse(status_code=201, content=payload)


# ── POST /tickets/{ticket_id}/run ───────────────────────────────────────────


@router.post("/{ticket_id}/run", status_code=202)
async def run_route(request: Request, background_tasks: BackgroundTasks, ticket_id: str) -> Any:
    """Start the workflow (agent+) and execute it in the background (P10-5).

    The 202 body is the queued run (contract §3.8): ``workflow_id``,
    ``ticket_id``, ``status="queued"``, and the ticket detail.  The conflict
    rules stay where they were (``ticket_service.start_run``): 409 when the
    workflow is ``waiting_for_approval`` or ``running``, or the ticket is
    resolved/closed.  Execution itself is a ``BackgroundTasks`` job —
    :func:`workflow_service.run_workflow_background` — so the response is not
    held open while the graph runs; the UI polls ``GET …/workflow`` instead.
    """
    profile = await _agent(request)
    if isinstance(profile, JSONResponse):
        return profile

    return await run_in_threadpool(_run_sync, background_tasks, ticket_id)


def _run_sync(background_tasks: BackgroundTasks, ticket_id: str) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        try:
            run = start_run(session, ticket)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        detail = get_ticket_detail(session, ticket)
        run_id, ticket_reference, thread_id = run.id, ticket.reference, run.thread_id
    # The session is closed before the job is queued: the graph runs its own
    # short sessions on the sync engine (workflow_service), so this request's
    # session must not outlive the 202 it returned.
    background_tasks.add_task(
        run_workflow_background, run_id, ticket_id, ticket_reference, thread_id
    )
    return JSONResponse(
        status_code=202,
        content={
            "workflow_id": run_id,
            "ticket_id": ticket_id,
            "status": "queued",
            "ticket": detail,
        },
    )


# ── GET /tickets/{ticket_id}/workflow ───────────────────────────────────────


@router.get("/{ticket_id}/workflow")
async def workflow_state_route(ticket_id: str) -> Any:
    """Latest run's shaped ``WorkflowState`` (F13), or ``null`` when the
    ticket has never run (contract §3.9).
    """
    return await run_in_threadpool(_workflow_state_sync, ticket_id)


def _workflow_state_sync(ticket_id: str) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        state = get_workflow_state(session, ticket)
    return JSONResponse(status_code=200, content=state)


# ── GET /tickets/{ticket_id}/events ─────────────────────────────────────────


@router.get("/{ticket_id}/events")
async def workflow_events_route(ticket_id: str) -> Any:
    """Events of the latest run, ordered by sequence (F13 inspectability)."""
    return await run_in_threadpool(_workflow_events_sync, ticket_id)


def _workflow_events_sync(ticket_id: str) -> JSONResponse:
    with _session_factory() as session:
        try:
            ticket = get_ticket(session, ticket_id)
        except TicketServiceError as exc:
            return _error(exc.status_code, exc.message)
        events = get_workflow_events(session, ticket)
    return JSONResponse(status_code=200, content={"events": events})


# ── Role helper ─────────────────────────────────────────────────────────────


async def _agent(request: Request) -> Profile | JSONResponse:
    """Return the caller's profile, or a ``{"detail": "insufficient role"}``
    403 response when the role is below ``agent``.

    ``require_role`` raises its own long 403 sentence; the contract's demo
    script (§6) expects the short one, so only that case is rewritten here.
    """
    try:
        return await require_role(Role.AGENT)(request)
    except HTTPException as exc:
        if exc.status_code == 403:
            return _error(403, "insufficient role")
        raise