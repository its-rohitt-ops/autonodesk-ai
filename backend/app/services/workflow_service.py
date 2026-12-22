"""Background execution of the support workflow — P10-5 (CLAUDE.md §4.1, §7.3).

The service layer of ``POST /tickets/{id}/run`` (contract §3.8).  The route
creates the run row (``ticket_service.start_run``) and hands it here; this
module owns what happens *after* the 202 goes out:

1. flip the run ``queued → running`` and the ticket ``new → in_progress``;
2. run the graph (:func:`agents.graph.run_workflow_once`) on its checkpointer,
   with ``workflow_id`` seeded into the state so the P10-6 tracer binds every
   node/tool/LLM event to this run (F13);
3. persist the final state into ``workflow_runs.state`` (what
   ``GET /tickets/{id}/workflow`` shapes, contract §3.9) and mark the run
   ``completed`` — or ``error`` with the failure reason.

Design rules this module keeps:

* **Never raises.**  A failed run is recorded, not re-raised into FastAPI:
  ``run_workflow_background`` swallows everything after the ticket/row lookup
  and writes ``workflow_runs.status = "error"``.  An agent watching the queue
  sees the failure on the next poll; the API process does not die.
* **Sync on a threadpool.**  Every database touch is a short sync session on
  ``get_sync_engine``; the graph itself is the only awaited part.  This matches
  the ticket routes' ``run_in_threadpool`` pattern and the tracer's worker
  threads (a run's events share the engine, so SQLite demo files stay usable).
* **The ticket text is read once.**  ``subject``/``body``/``customer_id`` are
  seeded into the state at the start; the nodes read them via
  ``agents.nodes.supervisor.ticket_text`` and never write them back.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from agents.graph import run_workflow_once
from agents.state import initial_state
from backend.app.core.database import get_sync_engine
from backend.app.repositories.repositories import TicketRepository, WorkflowRunRepository
from backend.app.schemas.common import TicketStatus
from backend.app.services.ticket_service import TicketServiceError

logger = logging.getLogger(__name__)

__all__ = ["run_workflow_background"]


# ── Small sync session helpers ──────────────────────────────────────────────


def _jsonable(state: dict[str, Any]) -> dict[str, Any]:
    """A JSON-safe copy of the final state for ``workflow_runs.state``.

    The state carries Pydantic models (``Classification``, ``SeverityAssessment``,
    ``RiskAssessment``, …); the ``JSON`` column serializes with the stdlib
    encoder, so each model is flattened with ``model_dump(mode="json")`` first.
    Unknown objects fall back to ``str`` — the blob is for inspection, not for
    re-hydration.
    """
    out: dict[str, Any] = {}
    for key, value in state.items():
        if isinstance(value, BaseModel):
            out[key] = value.model_dump(mode="json")
        else:
            out[key] = value
    return out


def _session_factory() -> Session:
    return Session(get_sync_engine())


def _mark_running(run_id: str, ticket_id: str) -> None:
    """``queued → running`` on the run row, ``new → in_progress`` on the ticket.

    Both writes happen in one session so a run never shows ``running`` while
    its ticket still looks untouched.  A ticket that is already ``in_progress``
    (a re-run after a waiting-on-customer reply) is left as it is.
    """
    with _session_factory() as session:
        runs = WorkflowRunRepository(session)
        runs.update(run_id, status="running")
        tickets = TicketRepository(session)
        ticket = tickets.get(ticket_id)
        if ticket is not None and ticket.status == TicketStatus.NEW:
            ticket.status = TicketStatus.IN_PROGRESS
        session.commit()


def _finalise(
    run_id: str, ticket_id: str, state: dict[str, Any] | None, error: str | None
) -> None:
    """Persist the end of a run: state blob, status, finished_at, ticket status.

    On success the run is ``completed``, its state JSON is the shaped state's
    source for ``GET /tickets/{id}/workflow``, and a ticket that is still
    ``in_progress`` becomes ``resolved``.  On failure the run is ``error`` with
    the truncated reason and the ticket stays where it was, so an agent can
    fix and re-run.
    """
    with _session_factory() as session:
        runs = WorkflowRunRepository(session)
        if error is None:
            runs.update_state(run_id, _jsonable(state) if state else {})
            runs.mark_finished(run_id)
            tickets = TicketRepository(session)
            ticket = tickets.get(ticket_id)
            if ticket is not None and ticket.status == TicketStatus.IN_PROGRESS:
                ticket.status = TicketStatus.RESOLVED
            session.commit()
        else:
            runs.mark_error(run_id, error)
            session.commit()


# ── The background task FastAPI runs after the 202 ─────────────────────────


def run_workflow_background(run_id: str, ticket_id: str, ticket_reference: str, thread_id: str) -> None:
    """Execute the graph for one queued run (a FastAPI ``BackgroundTasks`` job).

    Reads the ticket row for the state seed, runs
    :func:`agents.graph.run_workflow_once` on the run's ``thread_id``, then
    records the outcome via :func:`_finalise`.  Never raises: every failure
    path writes ``workflow_runs.status = "error"`` and logs, so the API
    process and the queued UI poll are unaffected.
    """
    try:
        with _session_factory() as session:
            ticket = TicketRepository(session).get(ticket_id)
            if ticket is None:  # pragma: no cover — FK + the route's 404
                raise TicketServiceError("ticket not found", 404)
            seed = initial_state(ticket_id, ticket_reference)
            seed["workflow_id"] = run_id
            seed["subject"] = ticket.subject
            seed["body"] = ticket.body
            seed["customer_id"] = ticket.customer_id

        _mark_running(run_id, ticket_id)
        state = run_workflow_once(seed, thread_id)
    except Exception as exc:  # noqa: BLE001 - a failed run is data, not a crash
        logger.exception(
            "workflow run failed",
            extra={"workflow_id": run_id, "ticket_id": ticket_id},
        )
        error = f"{type(exc).__name__}: {exc}"[:500]
        try:
            _finalise(run_id, ticket_id, None, error)
        except Exception:  # noqa: BLE001 - the run row must still record it
            logger.exception(
                "could not record a failed workflow run",
                extra={"workflow_id": run_id, "ticket_id": ticket_id},
            )
        return

    try:
        _finalise(run_id, ticket_id, dict(state), None)
    except Exception:  # noqa: BLE001 - same rule: a bookkeeping failure is logged
        logger.exception(
            "could not persist a finished workflow run",
            extra={"workflow_id": run_id, "ticket_id": ticket_id},
        )
        return
    logger.info(
        "workflow run completed",
        extra={"workflow_id": run_id, "ticket_id": ticket_id},
    )