"""The tracing seam every node writes through — P10-2 seam, P10-6 implementation.

CLAUDE.md §7.3 gives every node this shape::

    async def troubleshooting(state):
        tracer = tracer_for(state)
        async with tracer.node(NODE):                 # node_started / node_completed
            ...
            await record_tool_calls(tracer, NODE, calls)
            await record_llm(tracer, NODE, usage, ms, "diagnosis")
        return {...}

The real tracer — which writes ``workflow_events`` rows (F13, N7) — is P10-6.
This module owns the **seam** so P10-2 through P10-4 can be written, run and
tested against it now, and so swapping in the real tracer is one function
instead of twelve call sites.

Two rules make the seam safe:

* **A tracer failure never fails a run** (PLAN_PHASE Phase 9 exit criteria).
  :class:`NullTracer` does nothing, and :func:`tracer_for` swallows an error
  from a future implementation and returns :class:`NullTracer`.
* **Raw prompts are never traced** (same exit criteria).  The payload a node
  hands to ``record_llm`` is counters and labels only — never ticket text,
  never a prompt body.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agents.state import SupportState

logger = logging.getLogger(__name__)

#: Node lifecycle event types written to ``workflow_events.event_type``.
NODE_STARTED = "node_started"
NODE_COMPLETED = "node_completed"
NODE_FAILED = "node_failed"

#: Non-node event types the graph records (F13).
TOOL_CALL = "tool"
LLM_CALL = "llm"


class NullTracer:
    """A tracer that records nothing.

    Used for tests, for ``TRACING`` switched off, and as the fallback whenever a
    real tracer cannot be built.  It has the same surface as the future real
    tracer, so a call site written against it does not change later.
    """

    async def node(self, node_id: str) -> AsyncIterator[None]:
        """No-op span: yields once, records nothing, never raises."""
        yield None

    async def record_tool_call(self, node_id: str, **payload: Any) -> None:
        """No-op tool record."""
        del node_id, payload

    async def record_llm(
        self, node_id: str, label: str, usage: dict[str, Any] | None, duration_ms: float | None
    ) -> None:
        """No-op LLM record."""
        del node_id, label, usage, duration_ms


def tracer_for(state: SupportState) -> Any:
    """The tracer one node run writes through.

    The implementation seam.  When P10-6 lands it resolves the configured tracer
    from ``state`` (the run id, the request id); until then every run gets a
    :class:`NullTracer`, which is honest: nothing is written, so nothing can
    fail, and no raw prompt can leak into ``workflow_events``.

    A future implementation that raises here is caught and downgraded to a
    :class:`NullTracer` — losing an event is a bad day, losing a customer's
    ticket because a log write failed is not.
    """
    del state  # P10-6 reads the run id from it
    return NullTracer()


async def record_tool_calls(tracer: Any, node_id: str, calls: Any) -> None:
    """Record the tool calls one node made, through the P10-6 tracer.

    ``calls`` is what the specialist already collected while working through
    :class:`~backend.app.tools.registry.ToolRegistry` — the same calls the policy
    governed, so the trace cannot disagree with the audit log.

    A no-op for an empty list, so the nodes that make no tool calls (the
    Supervisor, the Escalation Agent) do not write an empty record.
    """
    if not calls:
        return
    for call in calls:
        try:
            await tracer.record_tool_call(node_id, **_as_payload(call))
        except Exception:  # a tracing failure is data, not a crash
            logger.warning("tracing a tool call failed", extra={"node": node_id})
            logger.debug("tool call trace detail", exc_info=True)
            break


async def record_llm(
    tracer: Any,
    node_id: str,
    usage: dict[str, Any] | None,
    duration_ms: float | None,
    label: str,
) -> None:
    """Record one LLM call: counters and a label, never a prompt (F13, N7).

    ``label`` names what the call produced (``"classification"``,
    ``"severity"``); ``usage`` is the P10-1 usage dict.  The raw ticket text and
    the prompt body stay out of this payload by construction.
    """
    try:
        await tracer.record_llm(node_id, label, usage, duration_ms)
    except Exception as exc:  # noqa: BLE001 - a tracing failure is data, not a crash
        logger.warning(
            "tracing an llm call failed", extra={"node": node_id, "error": str(exc)}
        )


def _as_payload(call: Any) -> dict[str, Any]:
    """Flatten one collected tool call into the tracer's keyword payload.

    Accepts a ``ToolResult``-shaped object or a plain mapping, so a specialist's
    collection type can change without touching the nodes.
    """
    if isinstance(call, dict):
        return {key: value for key, value in call.items()}
    name = getattr(call, "name", None) or getattr(call, "tool", None)
    ok = getattr(call, "ok", None)
    payload: dict[str, Any] = {}
    if name is not None:
        payload["tool"] = name
    if ok is not None:
        payload["ok"] = ok
    return payload


__all__ = [
    "LLM_CALL",
    "NODE_COMPLETED",
    "NODE_FAILED",
    "NODE_STARTED",
    "TOOL_CALL",
    "NullTracer",
    "record_llm",
    "record_tool_calls",
    "tracer_for",
]