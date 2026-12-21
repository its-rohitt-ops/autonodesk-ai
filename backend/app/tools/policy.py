"""Policy table for tool execution — the "policy half" of F9 (CLAUDE.md §7.4).

Every tool the agents can call is described here once: whether it writes, and
whether a human must approve it first.  The table is the single source of
truth the :class:`~backend.app.tools.registry.ToolRegistry` consults before it
runs anything, and the ``GET /settings`` / ``GET /mcp/tools`` introspection
routes (Phase 11+) will read from as well.

Rules this module enforces (PLAN_PHASE.md Phase 6):

- Reads need no approval.
- ``update_ticket`` needs none — it only writes ticket workflow fields.
- ``reset_demo_setting`` and ``create_refund_request`` need approval; refunds
  additionally honour ``APPROVAL_REQUIRED_FOR_REFUNDS`` and
  ``MAX_REFUND_WITHOUT_APPROVAL`` from settings.
- **Unknown tools always require approval** — a tool nobody registered must
  never execute zero-touch.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.app.core.config import Settings

# Tools that change customer-billable or account state and therefore always
# wait for a human decision (CLAUDE.md §7.4).
APPROVAL_REQUIRED_TOOLS: frozenset[str] = frozenset(
    {"reset_demo_setting", "create_refund_request"}
)

# Read-only tools: never write, never need approval (CLAUDE.md §7.4).
READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "get_customer",
        "get_subscription",
        "get_ticket_history",
        "search_docs",
        "check_service_status",
    }
)


@dataclass(frozen=True)
class ToolPolicyEntry:
    """The policy verdict for one tool call."""

    requires_approval: bool
    writes: bool
    known: bool
    reason: str


class ToolPolicy:
    """Deterministic approval/write policy for named tools."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def requires_approval(self, name: str, arguments: dict | None = None) -> bool:
        """True when a call to ``name`` must not execute without approval."""
        return self.describe(name, arguments).requires_approval

    def describe(
        self, name: str, arguments: dict | None = None
    ) -> ToolPolicyEntry:
        """Explain the verdict, for logs and the settings introspection route.

        Unknown tools are the safest case: not in the table → approval
        required, treated as a write.  Refunds are checked against settings so
        an operator can never widen the zero-touch window above the configured
        ``MAX_REFUND_WITHOUT_APPROVAL`` from this layer.
        """
        args = arguments or {}
        if name in APPROVAL_REQUIRED_TOOLS:
            if name == "create_refund_request" and self._refund_allowed(args):
                return ToolPolicyEntry(
                    requires_approval=False,
                    writes=True,
                    known=True,
                    reason="refund within MAX_REFUND_WITHOUT_APPROVAL",
                )
            writes = name in {"reset_demo_setting", "create_refund_request"}
            return ToolPolicyEntry(
                requires_approval=True,
                writes=writes,
                known=True,
                reason="consequential action (CLAUDE.md §7.4)",
            )
        if name in READ_ONLY_TOOLS:
            return ToolPolicyEntry(
                requires_approval=False,
                writes=False,
                known=True,
                reason="read-only lookup, no state change",
            )
        if name == "update_ticket":
            return ToolPolicyEntry(
                requires_approval=False,
                writes=True,
                known=True,
                reason="ticket workflow bookkeeping, no customer impact",
            )
        if name == "create_escalation":
            return ToolPolicyEntry(
                requires_approval=False,
                writes=True,
                known=True,
                reason="escalation is the safe path, never blocked",
            )
        # Unknown tool: conservative default.
        return ToolPolicyEntry(
            requires_approval=True,
            writes=True,
            known=False,
            reason="unknown tools always require approval",
        )

    # ── Internals ──────────────────────────────────────────────────────────

    def _refund_allowed(self, arguments: dict) -> bool:
        """A small refund may skip approval only if settings explicitly allow it.

        Defaults (``APPROVAL_REQUIRED_FOR_REFUNDS=True`` and
        ``MAX_REFUND_WITHOUT_APPROVAL=0``) mean *every* refund waits for a
        human; money is never moved zero-touch by default (CLAUDE.md rule 10).
        """
        settings = self._settings
        if settings is None:
            return False
        if settings.APPROVAL_REQUIRED_FOR_REFUNDS:
            return False
        amount = arguments.get("amount")
        if not isinstance(amount, int | float) or amount <= 0:
            return False
        return amount <= settings.MAX_REFUND_WITHOUT_APPROVAL


def default_policy() -> ToolPolicy:
    """A policy over the current cached settings."""
    from backend.app.core.config import get_settings

    return ToolPolicy(get_settings())