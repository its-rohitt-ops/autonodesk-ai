"""The single execute path for every tool — CLAUDE.md §7.4, PLAN_PHASE.md P6.

``ToolRegistry.execute(name, args, approved=...)`` is the *only* way tool code
runs:

- Unknown tools are refused unless the caller passes ``approved=True`` and the
  tool was registered late; the policy layer demands approval for anything it
  does not know.
- Consequential tools (refunds, demo-setting resets) refuse to execute unless
  ``approved=True``.  The Phase 6 demo checkpoint: a direct registry call to
  ``create_refund_request`` without ``approved=True`` writes nothing.
- Execution is bounded by ``TOOL_TIMEOUT_SECONDS``.
- Any exception becomes ``ToolResult(ok=False)`` — a tool failure never
  crashes the workflow graph.
- The same path runs for auto-resolved actions (Phase 10) and for actions a
  human approved through ``human_approval`` (Phase 11).  Nothing bypasses the
  registry.

The registry is process-wide and shared: ``get_tool_registry()`` builds it once
on first use (P6-1 alone, before P6-2/P6-3 land, yields an empty registry).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.app.core.config import get_settings
from backend.app.tools.policy import ToolPolicy

ToolFn = Callable[..., Any]


@dataclass
class ToolSpec:
    """One registered tool: the callable plus its LLM-facing description."""

    name: str
    description: str
    fn: ToolFn


@dataclass
class ToolResult:
    """Uniform outcome of a tool execution (never raises to the caller)."""

    ok: bool
    data: Any | None = None
    error: str | None = None


class ToolExecutionError(Exception):
    """Raised inside a tool when the registry should report failure."""


class ToolRegistry:
    """Registry + policy gate + timeout for all tool execution."""

    def __init__(self, policy: ToolPolicy | None = None) -> None:
        if policy is None:
            from backend.app.tools.policy import default_policy

            policy = default_policy()
        self._specs: dict[str, ToolSpec] = {}
        self._policy = policy

    # ── Registration ───────────────────────────────────────────────────────

    def register(self, name: str, description: str, fn: ToolFn) -> None:
        """Register one tool. Re-registering a name replaces it."""
        self._specs[name] = ToolSpec(name=name, description=description, fn=fn)

    def get(self, name: str) -> ToolSpec | None:
        """The spec for ``name``, or ``None`` when it is unknown."""
        return self._specs.get(name)

    def names(self) -> list[str]:
        """All registered tool names, sorted."""
        return sorted(self._specs)

    def list_tools(self) -> list[dict[str, Any]]:
        """``{name, description, requires_approval}`` — the MCP/agents shape."""
        out: list[dict[str, Any]] = []
        for name in self.names():
            entry = self._policy.describe(name)
            out.append(
                {
                    "name": name,
                    "description": self._specs[name].description,
                    "requires_approval": entry.requires_approval,
                }
            )
        return out

    # ── Execution ──────────────────────────────────────────────────────────

    async def execute(
        self, name: str, arguments: dict[str, Any] | None = None, *, approved: bool = False
    ) -> ToolResult:
        """Run one tool through the full gate. Never raises.

        Order of checks: unknown-tool approval → policy approval → timeout →
        execution.  Every verdict, success or failure, is returned as a
        ``ToolResult`` so callers (graph nodes, the MCP server) only branch on
        ``ok``.
        """
        args = arguments or {}
        spec = self._specs.get(name)
        entry = self._policy.describe(name, args)

        if spec is None:
            if not approved:
                return ToolResult(
                    ok=False,
                    error=f"unknown tool '{name}': unknown tools require approval",
                )
            return ToolResult(ok=False, error=f"unknown tool '{name}': not registered")

        if entry.requires_approval and not approved:
            return ToolResult(
                ok=False,
                error=f"tool '{name}' requires human approval ({entry.reason})",
            )

        timeout = get_settings().TOOL_TIMEOUT_SECONDS
        started = time.monotonic()
        try:
            data = await asyncio.wait_for(spec.fn(**args), timeout=timeout)
        except TimeoutError:
            return ToolResult(
                ok=False, error=f"tool '{name}' timed out after {timeout:g}s"
            )
        except Exception as exc:  # noqa: BLE001 - tool failures are data
            duration = (time.monotonic() - started) * 1000
            return ToolResult(
                ok=False,
                error=f"tool '{name}' failed after {duration:.0f}ms: {exc}",
            )
        return ToolResult(ok=True, data=data)

    def clear(self) -> None:
        """Drop all registrations (tests)."""
        self._specs.clear()


# ── Process-wide shared registry ────────────────────────────────────────────

_registry: ToolRegistry | None = None


def get_tool_registry() -> ToolRegistry:
    """The shared registry, built on first use.

    P6-1 leaves it empty; P6-2 and P6-3 populate it by registering their tool
    functions into ``get_tool_registry()`` at import of ``backend.app.tools``.
    Tests call :func:`reset_tool_registry` for isolation.
    """
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
        from backend.app.tools import support_tools, write_tools

        _ = (support_tools, write_tools)  # import side effect: registration
    return _registry


def reset_tool_registry() -> None:
    """Forget the shared registry (test isolation)."""
    global _registry
    _registry = None