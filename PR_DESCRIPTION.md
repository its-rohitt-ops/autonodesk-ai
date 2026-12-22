# Phase 11 — Approval and Escalation

## What this PR does

Adds the **approval gate** and **escalation path** to the support workflow — the two safety mechanisms that let the AI take risky actions only when a human approves, and hand dangerous situations to human teams immediately.

## Changes

### New files

- `agents/nodes/decide.py` — Three nodes: `escalation` (hand off to a human team), `human_approval` (pause via `interrupt()`, resume via `Command(resume=...)`), `memory_update` (write customer memory notes).
- `backend/app/services/approval_service.py` — `decide(approval_id, approved, decided_by, note)` service that validates, marks the request decided, and triggers `resume_workflow_background`.
- `backend/app/api/approvals.py` — `GET /approvals` (list, filter by ticket/status), `POST /approvals/{id}/approve` and `POST /approvals/{id}/reject` endpoints (agent role required).
- `scripts/demo_phase11.py` — Demo script that runs CD-1002 (refund → approval gate → approve → execute) and CD-1005 (security breach → escalation) end-to-end.

### Changed files

- `agents/graph.py` — Added `route_after_risk()` (checks `approval_required` first: high+approval→human_approval, high no-approval→escalation, medium+approval→human_approval, else→execute) and `route_after_approval()` (approved→execute, rejected→escalation). Registered 12 nodes total (was 9). Added `resume_workflow(thread_id, decision)` using `Command(resume=...)`.
- `agents/nodes/__init__.py` — Updated `GRAPH_NODES` to include `escalation`, `human_approval`, `memory_update`.
- `agents/nodes/resolution.py` — `execute_resolution` now reads `_approved` flag from state and passes `approved=approved` to `ToolRegistry.execute()` (was hardcoded `False`).
- `backend/app/services/workflow_service.py` — Added `_is_interrupted()` helper, `_handle_interrupt()` to pause runs as `waiting_on_approval`, and `resume_workflow_background(run_id, ticket_id, decision)`.
- `backend/app/main.py` — Mounted `approvals_router`.
- `backend/tests/workflow/test_graph_run.py` — Updated tests for the new routing: `WIRED_NODES` now includes all 12 nodes, `test_route_after_risk` checks the three branches, executor tests handle both resolved and escalated outcomes.
- `TASKS.md` — Marked P11-1 through P11-5 as Completed ✅.

## Key design decisions

1. **The `interrupt()` function** (from `langgraph.types`) pauses the graph and stores state in the checkpointer. The workflow resumes via `Command(resume=decision)`.

2. **The `_approved` flag** is set by `human_approval` on resume and read by `execute_resolution`. The tool registry enforces the policy — `execute_resolution` never self-grants approval.

3. **`resume_workflow_background` never raises** — it runs on a threadpool, catches all exceptions, logs them, and marks the run as `error`. This matches the pattern of `run_workflow_background`.

4. **The checkpointer** stores the full `SupportState` dict keyed by `thread_id` (the workflow UUID). It's a separate SQLite file (`data/checkpoints.db`) in demo mode, a Postgres table in cloud mode.

## Testing

- All 149 workflow tests pass (`backend/tests/workflow/`).
- All 898 backend tests pass (`backend/tests/`).
- Ruff check passes on all changed files.

## How to run the demo

1. Start the backend: `uvicorn backend.app.main:app --port 8000`
2. Run the demo: `python scripts/demo_phase11.py --base-url http://localhost:8000`

The demo runs two tickets:
- **CD-1002 (refund):** Pauses at the approval gate, approves it, resumes to execute the refund.
- **CD-1005 (security breach):** Routes directly to escalation, hands off to the security team.

## Dependencies

- LangGraph 0.2.2+ (`interrupt()` and `Command()` from `langgraph.types`)
- SQLAlchemy 2.0+ (checkpointer store)
- SQLite (demo) or PostgreSQL (cloud)

## Next steps

- Phase 12: Build the Next.js support console (ticket list, ticket detail, workflow panel).
- Phase 13: Add the ticket action screen (approve, reject, reply, request info, escalate).
- Phase 14: Evaluation thresholds, Docker images, Terraform, CI.

## Checklist

- [x] All tests pass
- [x] Ruff check passes
- [x] No new dependencies added
- [x] Demo script works
- [x] TASKS.md updated