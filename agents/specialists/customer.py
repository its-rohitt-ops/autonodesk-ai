"""Customer Agent — P9-3 (CLAUDE.md §7.1, F4; PLAN_PHASE Phase 8).

One node: ``customer_context``.  It loads everything the investigation needs
about *who* is asking — customer record, subscription, workspaces, previous
tickets, memory notes and open incidents — and returns a typed
:class:`~backend.app.schemas.workflow.CustomerContext`.

**No LLM call.**  This agent is pure data assembly over the tool registry
(``get_customer``, ``get_subscription``, ``get_ticket_history``) plus the
long-term memory facade; every field is a database fact, not a judgement, so a
model would only add latency and a failure mode.  Tools are the only access
path (CLAUDE.md §4.2 — agents never write SQL directly), and a tool failure
degrades that section instead of crashing the run: missing history is an
enhancement gap, never a workflow error.
"""

from __future__ import annotations

import logging
from typing import Any

from backend.app.schemas.common import Category, PlanTier, Severity
from backend.app.schemas.workflow import (
    CustomerContext,
    CustomerFacts,
    PriorTicket,
    SubscriptionFacts,
)
from backend.app.tools.registry import ToolRegistry, get_tool_registry

logger = logging.getLogger(__name__)

#: How many previous tickets to load — the same bound the tool enforces.
HISTORY_LIMIT = 10


class CustomerAgent:
    """Assemble the customer context for one ticket (F4).

    Stateless: ``run`` is a pure function of the customer id plus the tool
    registry it is given.  Tests inject a registry with stub tools; production
    uses the shared registry via ``get_tool_registry()``.
    """

    def __init__(
        self,
        registry: ToolRegistry | None = None,
        *,
        note_limit: int = 5,
    ) -> None:
        """Accept an optional registry (tests inject stubs) and note window."""
        self._registry = registry
        self._note_limit = max(0, int(note_limit))

    @property
    def _tools(self) -> ToolRegistry:
        return self._registry if self._registry is not None else get_tool_registry()

    # ── Node ────────────────────────────────────────────────────────────────

    async def run(self, customer_id: str) -> CustomerContext:
        """Load the whole F4 context for ``customer_id``.

        A missing customer is not an error: the context comes back with
        ``found=False`` and empty sections, so the graph can still route the
        ticket (and the supervisor's classification still stands).  Every
        section is independent — a failing subscription lookup leaves the rest
        of the context intact.

        Args:
            customer_id: The customer the ticket belongs to.

        Returns:
            A ``CustomerContext`` model: facts, subscription, workspaces,
            prior tickets, memory notes, incidents and the ``found`` flag.
        """
        customer = await self._tools.execute(
            "get_customer", {"customer_id": customer_id}
        )
        if not customer.ok or not isinstance(customer.data, dict):
            logger.warning(
                "Customer context: customer not found",
                extra={"customer_id": customer_id, "error": customer.error},
            )
            return CustomerContext(
                customer=CustomerFacts(customer_id=customer_id),
                found=False,
            )

        facts = _customer_facts(customer_id, customer.data)
        subscription = await self._subscription_facts(customer_id)
        workspaces = await self._workspace_names(customer_id)
        prior = await self._prior_tickets(customer_id)
        notes = self._memory_notes(customer_id)
        incidents = await self._incident_titles()

        logger.info(
            "Customer context assembled",
            extra={
                "customer_id": customer_id,
                "plan": str(facts.plan) if facts.plan else None,
                "prior_tickets": len(prior),
                "memory_notes": len(notes),
                "incidents": len(incidents),
            },
        )
        return CustomerContext(
            customer=facts,
            subscription=subscription,
            workspaces=workspaces,
            prior_tickets=prior,
            memory_notes=notes,
            incidents=incidents,
            found=True,
        )

    # ── Sections (each degrades on its own) ────────────────────────────────

    async def _subscription_facts(self, customer_id: str) -> SubscriptionFacts | None:
        """Billing and quota facts; ``None`` when the customer has none."""
        result = await self._tools.execute(
            "get_subscription", {"customer_id": customer_id}
        )
        if not result.ok or not isinstance(result.data, dict):
            return None
        data = result.data
        return SubscriptionFacts(
            seats=data.get("seats"),
            mrr=float(data["monthly_price"]) if data.get("monthly_price") is not None else None,
            status=str(data.get("status") or ""),
            renews_at=_optional_str(data.get("expires_at")),
        )

    async def _workspace_names(self, customer_id: str) -> list[str]:
        """Active workspace names — via the ticket history's workspace ids.

        The read-only tool surface exposes workspaces only through the ticket
        records that reference them; the full list is the graph's job (it
        loads the ticket with its workspace).  Here we report what the history
        tells us, deduplicated, so a repeat-customer ticket names its
        workspace even before the graph loads it.
        """
        history = await self._tools.execute(
            "get_ticket_history", {"customer_id": customer_id, "limit": HISTORY_LIMIT}
        )
        if not history.ok or not isinstance(history.data, list):
            return []
        names: list[str] = []
        for row in history.data:
            if isinstance(row, dict):
                reference = _optional_str(row.get("reference"))
                if reference and reference not in names:
                    names.append(reference)
        return names

    async def _prior_tickets(self, customer_id: str) -> list[PriorTicket]:
        """Previous tickets, newest first, enum fields coerced defensively."""
        history = await self._tools.execute(
            "get_ticket_history", {"customer_id": customer_id, "limit": HISTORY_LIMIT}
        )
        if not history.ok or not isinstance(history.data, list):
            logger.warning(
                "Customer context: ticket history unavailable",
                extra={"customer_id": customer_id, "error": history.error},
            )
            return []
        priors: list[PriorTicket] = []
        for row in history.data:
            if not isinstance(row, dict):
                continue
            reference = _optional_str(row.get("reference"))
            if not reference:
                continue
            priors.append(
                PriorTicket(
                    reference=reference,
                    subject=_optional_str(row.get("subject")) or reference,
                    status=_optional_str(row.get("status")) or "new",
                    category=_enum(Category, row.get("category")),
                    severity=_enum(Severity, row.get("severity")),
                    created_at=_optional_str(row.get("created_at")),
                )
            )
        return priors

    def _memory_notes(self, customer_id: str) -> list[str]:
        """Long-term note contents, newest first — best-effort, never fatal.

        A database failure here yields ``[]``: the run continues with the
        sections that did load (CLAUDE.md §7.5 — memory is an enhancement).
        """
        if not customer_id or self._note_limit <= 0:
            return []
        try:
            from sqlalchemy.orm import Session as SyncSession

            from backend.app.core.database import get_sync_engine
            from memory.long_term import LongTermMemory

            with SyncSession(get_sync_engine()) as session:
                notes = LongTermMemory(session).recall(
                    customer_id, limit=self._note_limit
                )
        except Exception:  # noqa: BLE001 - memory failure never breaks a run
            logger.warning(
                "Customer context: memory recall failed",
                extra={"customer_id": customer_id},
            )
            return []
        contents: list[str] = []
        for note in notes:
            content = _optional_str(note.get("content")) if isinstance(note, dict) else None
            if content:
                contents.append(content)
        return contents

    async def _incident_titles(self) -> list[str]:
        """Titles of open service incidents — context for 'it's down for everyone'."""
        result = await self._tools.execute("check_service_status", {})
        if not result.ok or not isinstance(result.data, dict):
            return []
        titles: list[str] = []
        for incident in result.data.get("incidents") or []:
            if isinstance(incident, dict):
                title = _optional_str(incident.get("title"))
                if title and title not in titles:
                    titles.append(title)
        return titles


# ── Pure helpers ─────────────────────────────────────────────────────────────


def _customer_facts(customer_id: str, data: dict[str, Any]) -> CustomerFacts:
    """Tool output dict → ``CustomerFacts`` (defensive on every field)."""
    plan = _enum(PlanTier, data.get("plan_tier"))
    return CustomerFacts(
        customer_id=customer_id,
        external_id=_optional_str(data.get("external_id")) or "",
        name=_optional_str(data.get("name")) or "",
        email=_optional_str(data.get("email")) or "",
        company=_optional_str(data.get("company")),
        plan=plan,
        status="active",
        is_enterprise=bool(data.get("is_enterprise", False)),
        region=_optional_str(data.get("region")) or "",
    )


def _enum(enum_cls: type, value: Any) -> Any:
    """Coerce a tool-supplied value into ``enum_cls`` or ``None``.

    Tools serialise enums with ``str()``, so the value is a plain string; an
    unexpected value (``"urgent"``, ``None``, a number) is ``None`` rather than
    an exception — context assembly must never fail on one bad field.
    """
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value.strip().lower())
        except ValueError:
            return None
    return None


def _optional_str(value: Any) -> str | None:
    """``str`` value or ``None`` — never ``"None"``."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


__all__ = ["HISTORY_LIMIT", "CustomerAgent"]