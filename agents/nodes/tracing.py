"""The tracing seam every node writes through — P10-2 seam, P10-6 implementation.

CLAUDE.md §7.3 gives every node this shape::

    async def troubleshooting(state):
        tracer = tracer_for(state)
        await tracer.started(NODE)                    # node_started event
        ...
        await record_tool_calls(tracer, NODE, calls)
        await record_llm(tracer, NODE, usage, ms, "diagnosis")
        await tracer.completed(NODE)                  # node_completed event
        return {...}

The seam is P10-2; the real tracer behind it is P10-6:
:class:`DbTracer` writes ``workflow_events`` rows (F13, N7) for the run whose
``workflow_id`` the state carries.  The nodes were written against this seam in
P10-2 through P10-4, so P10-6 changes this module only — no node changed.

Three rules make the seam safe:

* **A tracer failure never fails a run** (PLAN_PHASE Phase 9 exit criteria).
  :class:`NullTracer` does nothing, :func:`tracer_for` swallows any error and
  returns :class:`NullTracer`, and every method of :class:`DbTracer` swallows
  its own database errors.
* **Raw prompts are never traced** (same exit criteria).  The payload a node
  hands to ``record_llm`` is counters and labels only — never ticket text,
  never a prompt body.
* **A run with no database cannot be traced** (the node tests run nodes
  directly, outside a workflow run).  :func:`resolve_run_id` returns ``""``
  there, and :func:`tracer_for` hands out a :class:`NullTracer` — nothing is
  written, so nothing leaks and nothing fails.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

from starlette.concurrency import run_in_threadpool

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agents.state import SupportState

logger = logging.getLogger(__name__)

#: Node lifecycle event types written to ``workflow_events.event_type``.
NODE_STARTED = "node_started"
NODE_COMPLETED = "node_completed"
NODE_FAILED = "node_failed"

#: Non-node event types the graph records (F13).  Spelled to match the event
#: names the API contract and the events feed already use.
TOOL_CALL = "tool_called"
LLM_CALL = "llm_called"


class NullTracer:
    """A tracer that records nothing.

    Used for tests, for runs that have no ``workflow_id`` in their state, and as
    the fallback whenever a real tracer cannot be built.  It has the same
    surface as :class:`DbTracer`, so a call site written against it does not
    change later.
    """

    async def started(self, node_id: str) -> None:
        """No-op ``node_started`` record."""
        del node_id

    async def completed(self, node_id: str) -> None:
        """No-op ``node_completed`` record."""
        del node_id

    async def failed(self, node_id: str, reason: str) -> None:
        """No-op ``node_failed`` record."""
        del node_id, reason

    async def record_tool_call(self, node_id: str, **payload: Any) -> None:
        """No-op tool record."""
        del node_id, payload

    async def record_llm(
        self, node_id: str, label: str, usage: dict[str, Any] | None, duration_ms: float | None
    ) -> None:
        """No-op LLM record."""
        del node_id, label, usage, duration_ms


def resolve_run_id(state: SupportState) -> str:
    """The ``workflow_runs.id`` this state belongs to, or ``""``.

    The workflow service seeds ``workflow_id`` into the state when it starts a
    run; a state without it (a node test run directly, a graph invoked outside
    the service) has no run row to hang events on, and gets a ``NullTracer``.
    """
    value = state.get("workflow_id")
    return value.strip() if isinstance(value, str) else ""


class DbTracer:
    """The real tracer: one ``workflow_events`` row per traced thing (F13).

    Every write goes through :func:`~backend.app.core.database.get_sync_engine`
    in a worker thread — the same pattern the ticket writes use, because the
    session is sync SQLAlchemy and a node runs on the event loop.  The run is
    resolved **once per node run** (at the first event) and cached, so a node
    costs one lookup plus one insert per event.

    Sequence numbers are assigned by
    :meth:`~backend.app.repositories.repositories.WorkflowEventRepository.append_event`
    (``max(sequence) + 1`` per run), so events stay ordered by write time even
    when a resume interleaves.

    **Never raises** (the seam's first rule): each method logs a warning and
    returns.  Losing an event is a bad day; losing a customer's ticket because
    a log write failed is not.  The payload is labels and counters only — no
    raw prompt, no ticket text (N7).
    """

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        #: ``None`` until the first event proves the run row exists; ``False``
        #: once it is known to be absent, so a test database without run rows
        #: costs at most one failed lookup per run instead of one per event.
        #: A lock guards the flag because several nodes may trace in parallel.
        self._run_resolved: bool | None = None
        self._lock = threading.Lock()

    async def started(self, node_id: str) -> None:
        """Write the ``node_started`` event."""
        await self._write(node_id, NODE_STARTED, payload=None)

    async def completed(self, node_id: str) -> None:
        """Write the ``node_completed`` event."""
        await self._write(node_id, NODE_COMPLETED, payload=None)

    async def failed(self, node_id: str, reason: str) -> None:
        """Write the ``node_failed`` event with a short reason."""
        await self._write(node_id, NODE_FAILED, payload={"message": reason[:200]})

    async def record_tool_call(self, node_id: str, **payload: Any) -> None:
        """Write one ``tool_called`` event (the registry-governed call, F9)."""
        await self._write(node_id, TOOL_CALL, payload=_clean(payload))

    async def record_llm(
        self, node_id: str, label: str, usage: dict[str, Any] | None, duration_ms: float | None
    ) -> None:
        """Write one ``llm_called`` event: counters and a label, never a prompt."""
        counters = usage if isinstance(usage, dict) else {}
        await self._write(
            node_id,
            LLM_CALL,
            payload={"label": label, **counters},
            tokens_in=_int_or_none(counters.get("prompt_tokens")),
            tokens_out=_int_or_none(counters.get("completion_tokens")),
            cost_usd=_float_or_none(counters.get("estimated_cost_usd")),
            duration_ms=_float_or_none(duration_ms),
        )

    async def _write(
        self,
        node_id: str,
        event_type: str,
        *,
        payload: dict[str, Any] | None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        cost_usd: float | None = None,
        duration_ms: float | None = None,
    ) -> None:
        """Insert one event row on a worker thread.  Never raises."""
        if not self.run_id:
            return
        if self._run_resolved is False:
            return
        try:
            await run_in_threadpool(
                self._write_sync, node_id, event_type, payload,
                tokens_in, tokens_out, cost_usd, duration_ms,
            )
        except Exception as exc:  # noqa: BLE001 - telemetry is data, never a crash
            logger.warning(
                "tracing an event failed", extra={"node": node_id, "error": str(exc)}
            )

    def _write_sync(
        self,
        node_id: str,
        event_type: str,
        payload: dict[str, Any] | None,
        tokens_in: int | None,
        tokens_out: int | None,
        cost_usd: float | None,
        duration_ms: float | None,
    ) -> None:
        """The sync half of one write, on a worker thread."""
        from sqlalchemy.orm import Session

        from backend.app.core.database import get_sync_engine
        from backend.app.repositories.repositories import (
            WorkflowEventRepository,
            WorkflowRunRepository,
        )

        with Session(get_sync_engine()) as session:
            if self._run_resolved is None:
                resolved = WorkflowRunRepository(session).get(self.run_id) is not None
                with self._lock:
                    self._run_resolved = resolved
                if not resolved:
                    logger.warning(
                        "tracing to an unknown run",
                        extra={"run_id": self.run_id},
                    )
                    session.rollback()
                    return
            WorkflowEventRepository(session).append_event(
                self.run_id,
                node=node_id,
                event_type=event_type,
                payload=payload,
                duration_ms=duration_ms,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=cost_usd,
            )
            session.commit()


def _clean(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop ``None`` values so the stored payload stays small and honest."""
    return {key: value for key, value in payload.items() if value is not None}


def _int_or_none(value: Any) -> int | None:
    """A counter as ``int | None`` — a missing counter stays ``None``, not 0."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    """A duration/cost as ``float | None``; ``None`` when absent or unusable."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def tracer_for(state: SupportState) -> Any:
    """The tracer one node run writes through.

    Resolves the run id from ``state`` (seeded by the workflow service when it
    starts a run) and returns a :class:`DbTracer` bound to it.  A state with no
    run id — a node test, a graph run outside the service — gets a
    :class:`NullTracer`: nothing is written, so nothing can fail, and no raw
    prompt can leak into ``workflow_events``.

    An implementation that raises here is caught and downgraded to a
    :class:`NullTracer` for the same reason: losing an event is a bad day,
    losing a customer's ticket because a log write failed is not.
    """
    run_id = resolve_run_id(state)
    if not run_id:
        return NullTracer()
    try:
        return DbTracer(run_id)
    except Exception as exc:  # noqa: BLE001 - the seam never fails a run
        logger.warning("tracer could not be built", extra={"error": str(exc)})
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
    "DbTracer",
    "NullTracer",
    "record_llm",
    "record_tool_calls",
    "resolve_run_id",
    "tracer_for",
]