"""Approval decisions and workflow resumption — P11-2 (CLAUDE.md §4.1, F9).

The service layer of ``POST /approvals/{id}/approve`` and ``POST /approvals/{id}/reject``.
When a support agent approves or rejects a pending approval request, this module:

1. marks the ``approval_requests`` row ``approved`` or ``rejected``;
2. builds the decision dict ``{"approved": bool, "decided_by": str, "note": str | None}``;
3. resumes the paused workflow with :func:`agents.graph.resume_workflow` in a
   background task, so the graph continues to ``execute_resolution`` (approve)
   or ``escalation`` (reject).

Design rules:

* **Never grants approval itself** — it only records the human's decision and
  drives the graph.  The graph's ``human_approval`` node reads the decision and
  sets ``_approved``; the router then picks the branch.
* **The approval request must be pending** — a decided request is a 409, not a
  silent no-op.
* **The workflow run must be paused** — a run that is not ``waiting_on_approval``
  is a 409, not a resume.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from backend.app.core.database import get_sync_engine
from backend.app.repositories.repositories import (
    ApprovalRequestRepository,
    TicketRepository,
    WorkflowRunRepository,
)
from backend.app.schemas.common import TicketStatus
from backend.app.services.workflow_service import resume_workflow_background

logger = logging.getLogger(__name__)

__all__ = ["ApprovalServiceError", "decide"]


class ApprovalServiceError(Exception):
    """A business-rule failure during an approval decision."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _session_factory() -> Session:
    return Session(get_sync_engine())


def decide(
    approval_id: str,
    approved: bool,
    decided_by: str,
    note: str | None = None,
) -> dict[str, Any]:
    """Approve or reject a pending approval request and resume the workflow (F9).

    Marks the ``approval_requests`` row ``approved`` or ``rejected``, then
    resumes the paused workflow with the decision so the graph continues.

    Args:
        approval_id: the ``approval_requests.id`` to decide.
        approved: ``True`` to approve, ``False`` to reject.
        decided_by: the ``agents.id`` or ``profiles.id`` of the human who decided.
        note: an optional free-text note explaining the decision.

    Returns:
        The decision dict ``{"approved": bool, "decided_by": str, "note": str | None}``.

    Raises:
        ApprovalServiceError: 404 if the request or run is missing, 409 if the
            request is already decided or the run is not paused.
    """
    with _session_factory() as session:
        approvals = ApprovalRequestRepository(session)
        request = approvals.get(approval_id)
        if request is None:
            raise ApprovalServiceError("approval request not found", 404)

        if request.status != "pending":
            raise ApprovalServiceError(
                f"approval request is already {request.status}", 409
            )

        run = WorkflowRunRepository(session).get(request.run_id)
        if run is None:
            raise ApprovalServiceError("workflow run not found", 404)

        if run.status != "waiting_on_approval":
            raise ApprovalServiceError(
                f"workflow run is not paused (status={run.status})", 409
            )

        ticket = TicketRepository(session).get(request.ticket_id)
        if ticket is None:  # pragma: no cover — FK + the request's own ticket_id
            raise ApprovalServiceError("ticket not found", 404)

        # Mark the request decided.
        if approved:
            approvals.approve(approval_id, decided_by, note)
        else:
            approvals.reject(approval_id, decided_by, note)

        # The ticket goes back to in_progress so the UI shows it as active again.
        if ticket.status == TicketStatus.WAITING_ON_APPROVAL:
            ticket.status = TicketStatus.IN_PROGRESS

        # Capture IDs into locals before commit expires the ORM attributes.
        run_id = run.id
        ticket_id = request.ticket_id

        session.commit()

    decision: dict[str, Any] = {
        "approved": approved,
        "decided_by": decided_by,
        "note": note,
    }

    # Resume the graph in a background task.  The approval requests are marked
    # decided by human_approval on resume, not here.
    resume_workflow_background(run_id, ticket_id, decision)

    logger.info(
        "approval decision recorded",
        extra={
            "approval_id": approval_id,
            "approved": approved,
            "run_id": run_id,
            "ticket_id": ticket_id,
            "decided_by": decided_by,
        },
    )
    return decision