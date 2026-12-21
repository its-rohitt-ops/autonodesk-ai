"""Approval-gated write tools and the safe escalation path — P6-3.

Four tools, all writing through the shared registry (PLAN_PHASE.md Phase 6):

- ``update_ticket``       — ticket workflow bookkeeping; no approval.
- ``create_escalation``   — the *safe* path: escalations are never blocked.
- ``reset_demo_setting``  — **approval required** (touches account state).
- ``create_refund_request`` — **approval required** (touches money; the
  settings ``APPROVAL_REQUIRED_FOR_REFUNDS`` / ``MAX_REFUND_WITHOUT_APPROVAL``
  are the only knob, and both default to "always ask").

``create_refund_request`` deliberately writes a *request* row
(``resolution_actions`` with ``action_type="create_refund_request"`` and
``status="pending_approval"``) — no money moves, ever, from this tool.  The
refund itself is executed in Phase 11 through the same registry path after a
human approves (F9: refund approvals per week are never zero-touch).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.app.core.database import get_sync_engine
from backend.app.repositories.repositories import (
    EscalationRepository,
    ResolutionActionRepository,
    TicketRepository,
    WorkspaceRepository,
)
from backend.app.schemas.common import TicketStatus
from backend.app.tools.registry import get_tool_registry

# Statuses the update_ticket tool may write. Deliberately excludes
# waiting_on_approval: that transition belongs to the approval service
# (Phase 11), never to a tool.
_UPDATABLE_STATUSES: frozenset[str] = frozenset(
    {str(s) for s in TicketStatus} - {"waiting_on_approval"}
)


def _session() -> Session:
    return Session(get_sync_engine())


# ── Tool implementations ────────────────────────────────────────────────────


async def update_ticket(
    ticket_id: str,
    status: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Update a ticket's workflow fields (status and/or summary). No approval needed. Returns {id, reference, status, summary}."""
    updates: dict[str, Any] = {}
    if status is not None:
        if status not in _UPDATABLE_STATUSES:
            allowed = ", ".join(sorted(_UPDATABLE_STATUSES))
            raise ValueError(f"status must be one of: {allowed}")
        updates["status"] = status
    if summary is not None:
        summary = summary.strip()
        if not summary:
            raise ValueError("summary must not be blank")
        updates["summary"] = summary
    if not updates:
        raise ValueError("nothing to update: pass status and/or summary")

    with _session() as session:
        repo = TicketRepository(session)
        ticket = repo.get(ticket_id)
        if ticket is None:
            raise LookupError(f"ticket '{ticket_id}' not found")
        repo.update(ticket.id, **updates)
        session.commit()
        return {
            "id": ticket.id,
            "reference": ticket.reference,
            "status": str(ticket.status),
            "summary": ticket.summary,
        }


async def create_escalation(
    ticket_id: str, team: str, reason: str
) -> dict[str, Any]:
    """Escalate a ticket to a named team. This is the safe path and never needs approval. Returns {id, ticket_id, team, reason, status}."""
    team = (team or "").strip()
    reason = (reason or "").strip()
    if not team:
        raise ValueError("team must not be blank")
    if not reason:
        raise ValueError("reason must not be blank")

    with _session() as session:
        ticket = TicketRepository(session).get(ticket_id)
        if ticket is None:
            raise LookupError(f"ticket '{ticket_id}' not found")
        escalation = EscalationRepository(session).create(
            ticket_id=ticket.id,
            team=team,
            reason=reason,
            status="open",
        )
        # Keep the ticket status truthful; the route-level escalate in
        # Phase 4 additionally allows the human-driven flow.
        TicketRepository(session).update(ticket.id, status=TicketStatus.ESCALATED)
        session.commit()
        return {
            "id": escalation.id,
            "ticket_id": escalation.ticket_id,
            "team": escalation.team,
            "reason": escalation.reason,
            "status": escalation.status,
        }


async def reset_demo_setting(workspace_id: str) -> dict[str, Any]:
    """Reset a workspace's demo settings to defaults (usage counters, flags). APPROVAL REQUIRED. Returns {workspace_id, reset: true}."""
    workspace_id = (workspace_id or "").strip()
    if not workspace_id:
        raise ValueError("workspace_id must not be blank")

    with _session() as session:
        workspace = WorkspaceRepository(session).get(workspace_id)
        if workspace is None:
            raise LookupError(f"workspace '{workspace_id}' not found")
        # Demo semantics (mock integration, CLAUDE.md §1 non-goals): a reset
        # returns the workspace's usage counters to zero. No real billing or
        # account call happens in demo mode.
        WorkspaceRepository(session).update(
            workspace.id, storage_used_bytes=0
        )
        session.commit()
        return {"workspace_id": workspace.id, "reset": True}


async def create_refund_request(
    ticket_id: str, amount: float, reason: str
) -> dict[str, Any]:
    """Create a refund *request* awaiting human approval — no money moves here. APPROVAL REQUIRED. Returns {action_id, ticket_id, amount, status}."""
    amount = float(amount)
    reason = (reason or "").strip()
    if amount <= 0:
        raise ValueError("amount must be positive")
    if not reason:
        raise ValueError("reason must not be blank")

    with _session() as session:
        ticket = TicketRepository(session).get(ticket_id)
        if ticket is None:
            raise LookupError(f"ticket '{ticket_id}' not found")
        action = ResolutionActionRepository(session).create(
            ticket_id=ticket.id,
            action_type="create_refund_request",
            payload={"amount": amount, "currency": "USD", "reason": reason},
            requires_approval=True,
            status="pending_approval",
        )
        session.commit()
        return {
            "action_id": action.id,
            "ticket_id": action.ticket_id,
            "amount": amount,
            "status": action.status,
        }


# ── Registration into the shared registry ───────────────────────────────────

_WRITE_TOOLS: list[tuple[str, str, Any]] = [
    (
        "update_ticket",
        "Update a ticket's workflow fields (status, summary).",
        update_ticket,
    ),
    (
        "create_escalation",
        "Escalate a ticket to a named team with a reason (the safe path).",
        create_escalation,
    ),
    (
        "reset_demo_setting",
        "Reset a workspace's demo settings to defaults. Requires human approval.",
        reset_demo_setting,
    ),
    (
        "create_refund_request",
        "Create a refund request awaiting human approval. Requires approval; no money moves without it.",
        create_refund_request,
    ),
]

for _name, _description, _fn in _WRITE_TOOLS:
    get_tool_registry().register(_name, _description, _fn)