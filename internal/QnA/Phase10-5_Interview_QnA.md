# Phase 10-5: Interview Q&A — Graph Wiring and Run API

---

## 1. Big Picture

### Q: What did you build in Phase 10-5?

Three things: the LangGraph graph (`agents/graph.py`) that wires all nine nodes
into the §7.3 route, the background executor (`workflow_service.py`) that runs
the graph after the 202, and the API wiring that passes the thread_id so the
checkpointer can resume runs. Before this, the nodes were standalone — this phase
made them one pipeline.

### Q: Why not run the graph synchronously in the route?

Because the graph takes seconds (LLM calls, tool calls, database writes). A
synchronous route would hold the HTTP connection open for the entire run.
FastAPI's `BackgroundTasks` runs the executor after the response, so the agent
gets the 202 immediately and polls `/workflow` for progress.

### Q: What is `route_after_risk` and why does it always resolve?

It is the one branch point in the graph. It reads the `RiskAssessment` — high
risk (approval needed, policy escalation, critical severity, injection,
ungrounded reply) would route to `human_approval` or `escalation`. Those nodes
are Phase 11. Today, every branch returns `execute_resolution` — the risk score
is recorded and traced, the branch that acts on it comes with the approval gate.
The function exists so P11-1 replaces one `return` with a proper `if/elif`.

### Q: How is the checkpointer used?

`run_workflow_once` opens the SQLite checkpointer via `open_checkpointer()`,
builds the graph on it, and invokes with `thread_config(thread_id)`. The
`thread_id` is `workflow_runs.thread_id` — a UUID that ties the run's state to
the checkpointer. If the process dies, the next invocation finds the state at
the last node boundary. Phase 11's approval gate will resume on the same thread.

### Q: What is the pipeline contract?

Same as P10-2 through P10-4: each node returns only the slice(s) it owns plus
the two reducer keys (`completed_nodes`, `current_node`), and an `errors` key
only when something failed. The graph merges partial dicts into the state it
carries between nodes. No node writes another node's slice.

---

## 2. Technical Design

### Q: Why did you add `workflow_id`, `customer_id`, `subject`, `body` to `SupportState`?

LangGraph's state merging only carries keys the `TypedDict` declares. The
service seeds those keys before the first node runs, but without them declared
in `SupportState`, they were silently stripped — `workflow_id` was missing, so
`resolve_run_id` returned `""`, every node got a `NullTracer`, and no events
were written. This was the root cause of the "no events" test failure.

### Q: Why does the executor never raise?

Because a failed run is recorded, not re-raised into FastAPI. The agent watching
the queue sees the failure on the next poll (`workflow_runs.status = "error"`);
the API process does not die. Every failure path writes the error reason and
logs — the run row must record it even if the bookkeeping fails.

### Q: What is `_jsonable` and why was it needed?

The final state carries Pydantic models (`Classification`, `SeverityAssessment`,
`RiskAssessment`, etc.). The `workflow_runs.state` column is a JSON column that
serialises with the stdlib encoder, which does not know how to serialise Pydantic
models. `_jsonable` flattens each model with `model_dump(mode="json")` before
persisting. Without it, the run would complete but the state blob would raise
`TypeError: Object of type Classification is not JSON serializable`.

### Q: Why does the executor read the ticket text once?

Because the nodes read `subject`/`body` via `ticket_text()` and never write them
back. The seed is the only copy — the nodes do not re-fetch the ticket. This is
also what makes the run deterministic: the same seed always produces the same
starting state, regardless of whether the ticket was later edited.

### Q: What is the relationship between `thread_id` and `run_id`?

They are the same value (`workflow_runs.thread_id` is set to the run's UUID).
The `run_id` is the `workflow_runs.id` — the primary key that the tracer binds
events to. The `thread_id` is the checkpointer's key that binds state to a
resume point. They are the same UUID so a resumed run finds both its state and
its events under one identifier.

### Q: Why is `route_after_risk` a separate function?

Because it is the single place where the system decides "resolve" vs. "escalate"
vs. "hold for approval". P11-1 changes that function — nothing else in the graph
changes. Keeping the decision in one named function means the frontend, the
`GET /api/v1/agents` list, and the graph all agree by construction.

---

## 3. Error Handling and Resilience

### Q: What happens when the graph raises?

The executor catches it, writes `workflow_runs.status = "error"` with the
truncated reason, and logs. The ticket stays where it was (not moved to
`resolved`), so an agent can fix and re-run. The API never sees the exception.

### Q: What happens when `_finalise` fails?

The executor catches that too. The run row might not be updated, but the
exception is logged. The API process survives. This is the "bookkeeping failure
is logged, not raised" rule.

### Q: Why does the graph itself not catch exceptions?

Because a genuine bug in a node (a crash, a wrong type) must surface in the
error record. Swallowed exceptions hide bugs, and a silently-wrong resolution
plan is worse than a failed run. The executor catches the *consequence* of the
crash; the node does not catch the crash itself.

### Q: What is the tracer's failure mode?

A tracer failure never fails a run. `DbTracer` swallows its own database errors.
`tracer_for` swallows any error and returns `NullTracer`. A run with no
`workflow_id` gets `NullTracer` — nothing is written, nothing leaks. Losing an
event is a bad day; losing a customer's ticket because a log write failed is not.

---

## 4. Data and Integration

### Q: What does `POST /tickets/{id}/run` return?

`202 Accepted` with `{workflow_id, ticket_id, status: "queued", ticket}`. The
202 means the run is queued, not completed. The client polls `GET
/tickets/{id}/workflow` for progress.

### Q: What does `GET /tickets/{id}/workflow` show?

The shaped state from `workflow_runs.state` — the final state dict after the
graph completes, including `classification`, `severity`, `diagnosis`, `plan`,
`risk`, `summary`, `completed_nodes`, `token_usage`, and `status` (`queued`,
`running`, `completed`, or `error`).

### Q: What does `GET /tickets/{id}/events` show?

The `workflow_events` rows for the run — `node_started`, `node_completed`,
`tool_called`, `llm_called` — with timing, token counts and payloads. This is
the F13 guarantee: every node, tool call and LLM call is inspectable.

### Q: Does the ticket get updated?

Yes — the executor moves it from `in_progress` to `resolved` on success. On
failure, the ticket stays `in_progress` so an agent can fix and re-run. The
`execute_resolution` node also updates the ticket through the `update_ticket`
tool (the one action that needs no approval).

### Q: What about the `resolution_actions` rows?

They are written by `execute_resolution` (P10-4) with `status="planned"`.
Phase 11's approval flow creates `approval_requests` from them. This phase
does not create approval requests — it runs the graph that produces the rows.

---

## 5. Testing and Quality

### Q: How did you test this?

9 tests in `backend/tests/workflow/test_graph_run.py`: graph shape (nodes
registered, edges wired, route_after_risk returns execute_resolution), a full
run (run_workflow_once completes with the right completed_nodes), the executor
(run flips queued→running→completed, ticket moves to resolved, events land),
the failure path (an exception is recorded as error), and the API stack (202,
then completed, then events, then resolved ticket).

### Q: What was the hardest test to fix?

The API test — it runs the full stack through TestClient, which executes
`BackgroundTasks` before the response returns. The tracer writes are async
worker threads, so the events may not be written by the time the test polls.
The fix was a poll loop with retries, matching how the prod app would poll.

### Q: What was the root cause of the "no events" bug?

`SupportState` did not declare `workflow_id`. LangGraph's state merging only
carries declared keys, so the service's `seed["workflow_id"] = run_id` was
silently stripped. Every node got a `NullTracer` — no events were written.
Adding `workflow_id` to `SupportState` fixed it.

### Q: Did the full suite pass?

Yes — 897 tests passed (one flaky API test that was fixed with a poll loop),
and ruff reported no findings on the touched files.

---

## 6. Scalability and Performance

### Q: Can you run multiple tickets in parallel?

Yes — each run gets its own `thread_id` and its own checkpointer state. The
executor runs in `BackgroundTasks`, which FastAPI runs on a threadpool. Multiple
runs can be in-flight at once, each on its own thread.

### Q: What about the checkpointer at scale?

The SQLite checkpointer is for demo and development. At scale, the checkpointer
is Postgres (same `open_checkpointer` path, different driver). The `thread_id`
is the key — each run's state is isolated by thread, so concurrent runs do not
interfere.

### Q: How do you prevent runaway costs?

The fake LLM provider (DEMO_MODE) costs nothing. A real provider's costs are
tracked per node via `token_usage` reducers — the sum is in the state, and the
`GET /tickets/{id}/workflow` endpoint shows it. An operator can see which nodes
used the most tokens and which runs cost the most.

### Q: What happens when the graph is extended (P11-1)?

`route_after_risk` changes from one `return` to a proper `if/elif` that routes
to `human_approval` or `escalation`. Those nodes are added to the graph. The
checkpointer resumes on the same `thread_id` — the approval gate interrupts,
the human approves, the graph resumes from the interrupt point. Nothing else in
the graph or the executor changes.