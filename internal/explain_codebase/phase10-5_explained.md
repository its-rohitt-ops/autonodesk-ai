# Phase 10-5: Graph Wiring and Run API — Explained Simply

## Overview

By the end of Phase 10-4, every station of the pipeline existed as a separate function:
understanding, classifying, investigating (three stations), planning, scoring risk,
executing, and summarising. Each station could run on its own, each had been tested,
each was checkpointable. But they were not connected — nothing wired them into one
continuous run, and nothing could *start* a run from the API.

Phase 10-5 is the **assembly line** phase. It does three things:

1. **Builds the graph** — wires every node from P10-2, P10-3 and P10-4 into one
   LangGraph `StateGraph` in the correct route order, with the checkpointer attached.
2. **Runs the graph in the background** — `POST /tickets/{id}/run` creates a
   `workflow_runs` row (status `queued`), returns 202, then runs the graph in a
   background task so the API never blocks.
3. **Persists the result** — the final state is written to the run row (what
   `GET /tickets/{id}/workflow` shows), the ticket moves to `resolved`, and every
   node/tool/LLM event is written to `workflow_events` through the P10-6 tracer.

---

## The Pipeline Story

Before Phase 10-5, the nine stations were standalone. Now they are one line:

```
START → understand_ticket → classify_severity → customer_context
    → knowledge_retrieval → troubleshooting → resolution_planning
    → risk_check → (route_after_risk) → execute_resolution
    → ticket_summary → END
```

Every arrow is a `StateGraph` edge. The graph runs on a durable checkpointer
(SQLite or Postgres), so if the process dies mid-run, the next invocation finds
the state at the last node boundary. The run's `thread_id` is the checkpointer's
key — Phase 11's approval gate will resume on the same thread.

Two stops of the full §7.3 route are **Phase 11** and are not in this graph yet:
`human_approval` and `escalation` between `risk_check` and `execute_resolution`,
and `memory_update` after `ticket_summary`. Until they land, `route_after_risk`
always routes to `execute_resolution` — the risk score is recorded and traced, the
branch that acts on it comes with the approval gate.

---

## What Changed From the Outside

**Before Phase 10-5:** `POST /tickets/{id}/run` created a `workflow_runs` row and
returned 202. But no graph ran. The UI saw `queued` forever.

**After Phase 10-5:** `POST /tickets/{id}/run` creates the run row, returns 202,
then:

1. The run flips to `running` and the ticket to `in_progress`.
2. The graph runs all nine nodes in order.
3. The final state is saved, the run becomes `completed` (or `error`), and the
   ticket becomes `resolved`.
4. Every node lifecycle, tool call and LLM call is traced to `workflow_events`
   (F13).

An agent watching the ticket screen sees: queued → running → completed, with the
plan, risk score, resolution actions and a timeline of every step.

---

## The Graph: One Route, One Decision Point

The graph has nine nodes and exactly one branch — `route_after_risk`. This is the
single place where the system decides "resolve this" vs. "escalate or hold for
approval". Today, that decision always says "resolve", because the approval gate
and the escalation routing are Phase 11. But the function exists, it reads the
`RiskAssessment`, and the P11-1 change is to replace one `return` with a proper
`if/elif` — nothing else in the graph changes.

The nine nodes are added **by reference**, never re-decorated or wrapped:
each node module owns its state merges, its tracing and its node id. The graph
module owns only the wiring and the one branch.

---

## The Executor: `run_workflow_background`

This is the function that runs *after* the 202 is sent. It lives in
`backend/app/services/workflow_service.py` and is called by FastAPI's
`BackgroundTasks`. Its job:

1. **Read the ticket** — seed `workflow_id`, `subject`, `body`, `customer_id`
   into the state so the nodes and the tracer can use them.
2. **Mark the run `running`** — in one session, so the run row and the ticket
   row are consistent.
3. **Run the graph** — `run_workflow_once(state, thread_id)` opens the
   checkpointer, builds the graph on it, and invokes once.
4. **Record the outcome** — the final state is written to `workflow_runs.state`
   (the JSON blob the frontend reads), the run becomes `completed` (or `error`
   with the failure reason), and the ticket moves to `resolved`.

Three rules this executor keeps:

**Rule 1 — Never raises.** A failed run is recorded, not re-raised into FastAPI.
The agent watching the queue sees the failure on the next poll; the API process
does not die.

**Rule 2 — Sync on a threadpool.** Every database touch is a short sync session
on `get_sync_engine()`. The graph itself is the only awaited part. This matches
the ticket routes' pattern and keeps SQLite demo files usable.

**Rule 3 — The ticket text is read once.** The nodes read subject/body via
`ticket_text()` and never write them back. The seed is the only copy.

---

## The State: What the Graph Carries

`SupportState` is a `TypedDict` with three kinds of keys:

| Kind | Examples | How they merge |
|------|----------|----------------|
| Plain seed keys | `ticket_id`, `ticket_reference`, `workflow_id`, `customer_id`, `subject`, `body` | Last-write-wins |
| Typed slices | `classification`, `severity`, `diagnosis`, `plan`, `risk`, `summary` | Overwritten by the node that owns them |
| Cumulative reducers | `token_usage`, `errors`, `completed_nodes` | Appended/summed, order kept |

The service seeds the plain keys before the first node runs. The nodes write
their typed slices. The reducers track what happened across the whole run.

---

## The Tracer: Every Event Lands

The P10-6 tracer (`agents/nodes/tracing.py`) is already built and tested. Phase
10-5 is what connects it: the service seeds `workflow_id` into the state, and
every node's `tracer_for(state)` call returns a `DbTracer` bound to that run.
Each node writes `node_started` and `node_completed` events; tools write
`tool_called`; LLM calls write `llm_called`. The `GET /tickets/{id}/events`
endpoint returns them unchanged.

A run with no `workflow_id` (a node test run directly) gets a `NullTracer` —
nothing is written, nothing can fail, no prompt leaks into the events table.

---

## Error Handling: A Failed Run Is Data

The executor catches everything after the ticket lookup. A failure writes
`workflow_runs.status = "error"` and a truncated reason. The ticket stays where
it was, so an agent can fix and re-run. The API never sees the exception.

The graph itself does not catch exceptions either — that is intentional. A
genuine bug in a node (a crash, a wrong type) must surface in the error record.
Swallowed exceptions hide bugs, and a silently-wrong resolution plan is worse
than a failed run.

---

## Why This Matters (Business Value)

**Before Phase 10-5**, the pipeline was a collection of parts. An agent could
not trigger a run, could not see progress, and could not inspect what happened.

**After Phase 10-5**, an agent clicks "Run AI workflow" and sees:

- The run go from queued to running to completed
- Every node's output in the workflow state (plan, risk, diagnosis, summary)
- A timeline of every step, tool call and LLM call with timing and token counts
- The ticket resolved automatically (or flagged with the failure reason)
- Every consequential action waiting for human approval (Phase 11)

The AI does the thinking, the paperwork and the tracing; the human sees exactly
what happened and approves anything that costs money. That is the product's core
promise — and Phase 10-5 is where it becomes observable.

---

## The Files We Created or Changed

| File | What it holds |
|------|---------------|
| `agents/graph.py` | The §7.3 graph: `build_graph`, `route_after_risk`, `run_workflow_once` |
| `backend/app/services/workflow_service.py` | The background executor: `run_workflow_background`, `_mark_running`, `_finalise`, `_jsonable` |
| `backend/app/api/tickets.py` | Updated: `run_route` passes `thread_id` to the background task |
| `agents/state.py` | Updated: `SupportState` now declares `workflow_id`, `customer_id`, `subject`, `body` |
| `backend/tests/workflow/test_graph_run.py` | 9 tests: graph shape, full run, executor, failure path, API stack |

The tracer (`agents/nodes/tracing.py`) and the nodes (`agents/nodes/`) were built
in P10-2 through P10-6 — this phase wires them together and makes the run
observable end-to-end.

---

## In a Nutshell

**Phase 10-5 built the assembly line** — the part of the system that connects
every node into one graph, runs it in the background from the API, persists the
result, and traces every step. The nine stations that were standalone now form
one pipeline: understand → classify → investigate → plan → risk → execute →
summarise. An agent clicks "run" and sees a complete, inspectable, checkpointed
run — and the one thing the system can never do is approve itself: refunds,
resets and anything else consequential stop at the gate and wait for a human.