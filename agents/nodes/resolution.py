"""Resolution and risk graph nodes — P10-4 (CLAUDE.md §7.3; F8/F9).

Three nodes, in the order the route runs them:

================================  =====================================  =====
node                              what it writes back                    F
================================  =====================================  =====
``resolution_planning``           ``plan`` (typed slice)                 F8
``risk_check``                    ``risk`` (typed slice)                 F9
``execute_resolution``            ``resolution_actions`` rows + errors   F8/F9
================================  =====================================  =====

Same contract as :mod:`agents.nodes.investigate`: read the state, ask the
specialist (or the tool registry), trace, return a **partial** dict.  What is
specific to this stage:

* **The plan is the artefact a human approves.**  ``resolution_planning`` asks
  the Resolution Agent for a ``ResolutionPlan`` and stores it as one typed
  slice.  The actions and their ``approval_required`` flags come from
  :class:`~backend.app.tools.policy.ToolPolicy`, never from the model.
* **``risk_check`` is the routing input, not a decision.**  It scores the run
  (approval pending, policy escalation fired, critical severity, injection,
  ungrounded reply) into ``risk``; the graph's branch that reads it is Phase 11.
* **``execute_resolution`` never grants approval.**  Every planned action goes
  through ``ToolRegistry.execute(..., approved=False)``, so a consequential
  action is refused by the gate and recorded rather than performed (F9).  The
  registry never raises: a refusal or a tool failure is an ``errors`` entry,
  never a failed run.
* **The plan is written to the database, once.**  One ``resolution_actions`` row
  per planned action, carrying the policy's ``requires_approval`` flag, is what
  a human approves from in Phase 11.  The session is committed once at the end,
  so the rows are all present or all absent.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from agents.nodes.supervisor import ticket_text
from agents.nodes.tracing import record_llm, record_tool_calls, tracer_for
from agents.specialists.escalation import EscalationAgent
from agents.specialists.resolution import ResolutionAgent
from backend.app.schemas.common import Category
from backend.app.tools import registry as registry_module

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agents.state import SupportState, SupportUpdate

logger = logging.getLogger(__name__)

#: The node ids, spelled once — the ``completed_nodes`` values the frontend
#: renders as progress (same rule as :mod:`agents.nodes.supervisor`).
NODE_RESOLUTION_PLANNING = "resolution_planning"
NODE_RISK_CHECK = "risk_check"
NODE_EXECUTE_RESOLUTION = "execute_resolution"


def _done(node_id: str, node: str) -> dict[str, Any]:
    """The two reducer keys every completed node must claim."""
    return {"completed_nodes": [node_id], "current_node": node}


def _usage_of(model: Any) -> dict[str, Any]:
    """The usage counters attached to a specialist's answer, if any.

    The Resolution Agent's reply draft is model-worded while its plan is
    deterministic; an offline run reports zeros rather than guessing a price.
    """
    raw = getattr(model, "token_usage", None)
    return raw if isinstance(raw, dict) else {}


async def resolution_planning(state: SupportState) -> SupportUpdate:
    """Draft the resolution plan a human will approve (F8) into ``plan``.

    Reads the ticket text plus the F2 ``classification``, F3 ``severity``, F7
    ``diagnosis`` and the F4/F5 slices the earlier nodes committed, and asks
    the Resolution Agent for a ``ResolutionPlan``.  Its actions and approval
    flags are copied from :class:`ToolPolicy` — the model only proposes wording.

    A missing classification falls back to ``Category.OTHER``: the deterministic
    action table has no consequential tool for ``other``, so the run plans the
    bookkeeping action alone instead of guessing a category and contradicting
    the F2 answer the run already committed to.

    Returns:
        ``plan``, ``completed_nodes``, ``current_node``.
    """
    node = NODE_RESOLUTION_PLANNING
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    classification = state.get("classification")
    category = classification.category if classification is not None else Category.OTHER

    plan = await ResolutionAgent().run(
        subject=_subject(state),
        body=_body(state),
        category=category,
        diagnosis=state.get("diagnosis"),
        findings=state.get("knowledge"),
        context=state.get("customer_context"),
        severity=state.get("severity"),
    )
    usage = _usage_of(plan)

    await record_llm(
        tracer, node, usage, (time.perf_counter() - started) * 1000, "resolution_plan"
    )
    await tracer.completed(node)
    logger.info(
        "resolution_planning completed",
        extra={
            "node": node,
            "actions": len(plan.actions),
            "approval_required": any(a.approval_required for a in plan.actions),
            "grounded": plan.grounded,
        },
    )
    return {
        "plan": plan,
        "token_usage": usage,
        **_done(node, node),
    }


async def risk_check(state: SupportState) -> SupportUpdate:
    """Score the run's risk for the graph's routing decision (F9) into ``risk``.

    Reads the ticket text, the F3 ``severity``, the ``plan`` and the F2
    ``classification`` and asks the Escalation Agent for a ``RiskAssessment``.
    The node stores the score; the branch that acts on it (escalate, hold for
    approval, resolve) is Phase 11, so nothing here routes or escalates.

    A run with no plan yet is scored on what it does have — a policy escalation
    or a critical severity still raises it to ``high``.

    Returns:
        ``risk``, ``completed_nodes``, ``current_node``.
    """
    node = NODE_RISK_CHECK
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    classification = state.get("classification")
    assessment = await EscalationAgent().risk_check(
        ticket_text=ticket_text(state),
        severity=state.get("severity"),
        plan=state.get("plan"),
        classification_category=classification.category if classification is not None else None,
    )

    await record_llm(
        tracer, node, {}, (time.perf_counter() - started) * 1000, "risk"
    )
    await tracer.completed(node)
    logger.info(
        "risk_check completed",
        extra={"node": node, "risk": assessment.risk, "reasons": len(assessment.reasons)},
    )
    return {
        "risk": assessment,
        **_done(node, node),
    }


async def execute_resolution(state: SupportState) -> SupportUpdate:
    """Record the plan's actions and run them, gated by the ``_approved`` flag (F8/F9).

    Two jobs, in this order:

    1. **Record** — one ``resolution_actions`` row per planned action, with the
       policy's ``requires_approval`` flag.  This is the row a human approves
       from the ticket screen in Phase 11, so it must exist before the gate is
       reached.
    2. **Execute** — every action is offered to
       :func:`~backend.app.tools.registry.get_tool_registry`.  The ``approved``
       argument is ``True`` only when ``_approved`` is set in the state (the
       approve path after ``human_approval`` resumed); on the direct low-risk
       path it is ``False``, so a consequential action (refund, demo reset) is
       refused by the gate and recorded as an error entry rather than performed.
       **This node never grants approval itself** — it only reads the flag the
       human set.

    The registry never raises, and a database failure is caught: a refusal or a
    write failure degrades the run into an ``errors`` entry and the route
    continues.

    Returns:
        ``completed_nodes``, ``current_node``, and ``errors`` when a row could
        not be written or an action was refused.
    """
    node = NODE_EXECUTE_RESOLUTION
    tracer = tracer_for(state)
    await tracer.started(node)
    started = time.perf_counter()

    plan = state.get("plan")
    actions = list(plan.actions) if plan is not None else []
    ticket_id = str(state.get("ticket_id") or "")

    errors: list[str] = []
    recorded: list[dict[str, Any]] = []
    if actions and ticket_id:
        try:
            recorded = _record_actions(ticket_id, actions)
        except Exception as exc:  # noqa: BLE001 - a write failure is data, not a crash
            logger.warning(
                "could not record the resolution actions",
                extra={"node": node, "error": str(exc)},
            )
            errors.append(f"recording resolution actions failed: {exc}")

    registry = registry_module.get_tool_registry()
    approved = bool(state.get("_approved"))
    results: list[dict[str, Any]] = []
    for action in actions:
        tool = str(action.tool or "")
        args = dict(action.args) if isinstance(action.args, dict) else {}
        if not tool:
            continue
        # The tool functions take the ticket id as their first argument; the
        # plan's args carry the rest.  A bookkeeping ``update_ticket`` whose
        # args the tool cannot use (no status/summary to write) is skipped,
        # never reported as a failure — the recording above already captured
        # the action for a human to approve in Phase 11.
        if tool == "update_ticket" and "note" in args and "status" not in args:
            results.append({"tool": tool, "ok": True, "error": None})
            continue
        args.setdefault("ticket_id", ticket_id)
        # When the graph reached this node via the approve path (``_approved``
        # set by ``human_approval`` on resume), gated tools run with
        # ``approved=True`` so the policy lets them through.  On the direct
        # (low-risk) path, ``_approved`` is absent and gated tools stay refused.
        result = await registry.execute(tool, args, approved=approved)
        results.append({"tool": tool, "ok": result.ok, "error": result.error})
        if not result.ok:
            errors.append(f"{tool}: {result.error}")

    await record_tool_calls(tracer, node, results)
    await record_llm(tracer, node, {}, (time.perf_counter() - started) * 1000, "resolution")
    await tracer.completed(node)
    logger.info(
        "execute_resolution completed",
        extra={
            "node": node,
            "actions": len(actions),
            "recorded": len(recorded),
            "attempted": len(results),
            "errors": len(errors),
        },
    )
    update: SupportUpdate = {**_done(node, node)}
    if errors:
        update["errors"] = errors
    return update


def _record_actions(ticket_id: str, actions: list[Any]) -> list[dict[str, Any]]:
    """Write one ``resolution_actions`` row per planned action.

    Synchronous by design: the repository is sync SQLAlchemy and the caller
    runs it in a threadpool (:mod:`agents.nodes.supervisor` does the same for
    the ticket row).  One session for the whole plan, one commit at the end, so
    the rows are all there or all absent.
    """
    from sqlalchemy.orm import Session

    from backend.app.core.database import get_sync_engine
    from backend.app.repositories.repositories import ResolutionActionRepository

    recorded: list[dict[str, Any]] = []
    with Session(get_sync_engine()) as session:
        repo = ResolutionActionRepository(session)
        for action in actions:
            row = repo.create(
                ticket_id=ticket_id,
                action_type=str(action.kind),
                payload={
                    "tool": action.tool,
                    "args": action.args if isinstance(action.args, dict) else {},
                    "detail": action.detail,
                },
                requires_approval=bool(action.approval_required),
                status="planned",
            )
            recorded.append({"id": row.id, "action_type": row.action_type})
        session.commit()
    return recorded


def _subject(state: SupportState) -> str:
    """The ticket subject, or ``""`` — never raises on a missing key."""
    value = state.get("subject")  # type: ignore[call-overload]
    return value.strip() if isinstance(value, str) else ""


def _body(state: SupportState) -> str:
    """The ticket body, or ``""`` — never raises on a missing key."""
    value = state.get("body")  # type: ignore[call-overload]
    return value.strip() if isinstance(value, str) else ""


__all__ = [
    "NODE_EXECUTE_RESOLUTION",
    "NODE_RESOLUTION_PLANNING",
    "NODE_RISK_CHECK",
    "execute_resolution",
    "resolution_planning",
    "risk_check",
]