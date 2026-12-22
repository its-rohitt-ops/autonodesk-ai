# Phase 10-6: Interview Q&A — Workflow Tracer and Events API

---

## 1. Big Picture

### Q: What did you build in Phase 10-6?

The real workflow tracer. Every node already called a tracing seam (`tracer.started`,
`record_llm`, `record_tool_calls`, `tracer.completed`) since Phase 10-1, but the seam
always returned a no-op tracer. This phase implemented `DbTracer`, which persists
`workflow_events` rows — node lifecycle, LLM calls with token and cost counters, tool
calls with outcomes — plus the selector that decides when recording happens. That
delivers F13: every node, tool call and LLM call is inspectable.

### Q: Why was this phase so small if it delivers a headline requirement?

Because the architecture was built for it. The call sites in nine nodes, the
`workflow_events` table, the repository with automatic sequencing, and the read API
`GET /tickets/{id}/events` all existed already. Filling a well-shaped seam meant two
inserted lines per node and one new module — zero changes to state, graph or API
contracts. That is the payoff of designing the seam early.

### Q: What are the two tracer implementations and why both?

`DbTracer` writes real event rows and is used whenever the state carries a valid
`workflow_id` — i.e. every production run. `NullTracer` does nothing and is used for
any state without one: unit tests that run nodes directly, orphan states, graphs run
outside the service. Having both means the nodes' code is identical in every context,
and the choice is made once, in `tracer_for`.

### Q: What is the "telemetry never raises" rule and why does it matter?

It is the project spec's rule for observability code: a logging failure must never
fail the workflow. Customer tickets are processed by the same nodes that report
their own progress — if a database blip crashed the node, logging would become the
most dangerous component in the system. Every tracer method swallows its exceptions
and logs a warning instead; a test proves a deliberately broken tracer does not stop
a node from returning its full result.

### Q: What makes this "an events API" and not just logging?

The events are structured, sequenced and queryable, not free text. Each row carries
a run id, a node name, a typed event name, a sequence number assigned in-transaction,
and — for LLM calls — tokens and cost on dedicated columns. The existing
`GET /tickets/{id}/events` endpoint replays them in order, which is what the Phase 13
ticket screen will render as a live timeline.

---

## 2. Technical Design

### Q: How does `tracer_for` decide which tracer to return?

It reads the run's identity card: `resolve_run_id(state)` returns the stripped string
of `state["workflow_id"]`, or `""` if the key is absent or not a string. Empty means
`NullTracer`; a non-empty id means `DbTracer(run_id)`, whose construction is itself
wrapped so even a failure there degrades to the no-op. One decision point, no
"am I in a test?" special cases.

### Q: Why write from a threadpool instead of the event loop?

Nodes are coroutines on a single event loop; a synchronous SQLAlchemy commit inside
a coroutine blocks every other in-flight workflow. `starlette.concurrency
.run_in_threadpool` dispatches each `_write_sync` to anyio's worker threads — the
same pool FastAPI uses for sync endpoints — so the loop never blocks. A background
queue was rejected: it would add a broker and consumer for ~30 tiny rows per run, and
make events eventually-consistent, which breaks the UI contract that a node's
`completed` event exists when the poller sees the node finish.

### Q: How are event sequence numbers guaranteed correct?

The tracer never assigns them. `WorkflowEventRepository.append_event` computes the
next sequence for the run inside the write transaction, so two concurrent writers to
the same run cannot collide and the log replays deterministically. The tracer's job
is the payload; the repository's job is the numbering.

### Q: What happens if the `run_id` does not exist in the database?

The tracer resolves run existence once — on the first write — with a small SELECT
cached behind a `threading.Lock`. If the run is missing, it warns once and every
later write is a no-op: one failed lookup per tracer, not one per event, and the lock
makes the check race-free.

### Q: Why are tokens and cost on their own columns instead of in the JSON payload?

Because the business questions are column questions: "what did this run cost?",
"which stations burn the most tokens?". Burying counters in JSON makes those JSON-
scraping queries. The payload keeps labels only. And the coercers map a missing
counter to `None`, never to `0` — unknown must stay distinguishable from free, or
the cost metrics silently lie.

### Q: How is payload privacy (N7) enforced?

At the producer, in one module: payloads carry labels, counters and a failure reason
truncated to 200 characters; `_clean` drops `None` values; the Phase 7 secret
scrubber stands between any tool result and the row. Ticket text and prompt bodies
never enter a payload — and a test asserts that the serialized event log of a full
run contains neither the ticket body nor a planted secret string.

### Q: Why `tool_called` and `llm_called` as the event names?

Because `ticket_service.build_workflow_event` — the read side — already published
those names in the API contract. Matching the consumer's existing vocabulary meant
producer and consumer agreed with no new interface and no frontend rework.

### Q: What did the node wiring actually look like?

Two lines per station: `await tracer.started(node)` right after `tracer_for(state)`,
and `await tracer.completed(node)` after the station's last recorded action (after
`record_llm`, or after `record_tool_calls` + `record_llm` in `execute_resolution`).
No wrapper functions — a wrapper would hide the telemetry contract; direct calls keep
every trace point grep-visible.

---

## 3. Failure and Safety Scenarios

### Q: What happens when the database is completely down?

Every tracer method catches the exception, logs a warning with the run id, and
returns. The node completes, the graph proceeds, the checkpoint is saved — the only
loss is the missing telemetry, visible in the JSON logs. The tests inject a raising
engine and assert the node still returns its full slice with no errors.

### Q: What if two threads write events for the same run at once?

Sequencing is assigned in-transaction by the repository, so ordering stays correct.
Each write is its own short-lived session and its own transaction — a lost event
never rolls back its neighbours. The tracer's run-existence cache is lock-guarded.

### Q: Why does a state without `workflow_id` get a no-op tracer instead of raising?

Because states without a run id are legitimate: node tests run nodes directly, and
a resumed or replayed state may be detached from its run. Raising there would make
the tracer's plumbing a test-breaking hazard. The honest rule is "there is no run to
attribute events to, so record nothing" — silent, safe, and exactly what the tests
want.

### Q: Can the tracer leak data into the events table by accident?

Only through a payload a caller builds — but the module defines the payload contract
(labels and counters), `_clean` strips empties, and the scrubber catches secrets.
Plus the dedicated tests: a full run's serialized log is checked for the ticket text
and a planted credential, and neither appears. The truncation on `node_failed`
reasons also bounds what a runaway exception message can store.

---

## 4. Testing

### Q: How did you test a tracer that writes to a database?

A file-backed SQLite engine with `StaticPool` and `check_same_thread=False`,
monkeypatched into `backend.app.core.database.get_sync_engine` so the worker thread's
sessions reach the same engine, and the run row committed like `start_run` writes it.
Thirteen tests cover: selection (`resolve_run_id`, `tracer_for`), the four event
kinds, column mapping and `None`-preservation, truncation, the privacy assertions,
the unknown-run path, the raising-engine path, the raising-tracer path, and one
end-to-end test where a real node call writes its real lifecycle events through the
seam.

### Q: Why did existing tests not need changes?

Because they run nodes directly, and a directly-run node's state has no
`workflow_id` — so `tracer_for` hands them the `NullTracer` exactly as before. The
seam's selection rule *is* the backward-compatibility mechanism. Only one test's
name and comment changed ("no-op tracer today" → "the real tracer lives in
test_tracing.py").

### Q: How do you keep the tests offline and deterministic?

The suite's conftest pins `LLM_PROVIDER=fake` and removes any real keys or proxy
variables; the tracer test uses only local files and no network (the suite's
`offline_guard` fails a test that opens a socket). No sleeps: the threadpool dispatch
is awaited, so assertions run after the writes are committed.

---

## 5. Trade-offs and Alternatives

### Q: Why not use LangSmith or an APM for this instead?

LangSmith remains available as an optional *external* observability layer. But F13
is a product requirement: support agents must see the run's steps from the product
itself, without deploying a third-party service or trusting an external account.
The events table is the product's own audit trail — queryable by the app's own
credentials, retained by the app's own retention policy.

### Q: Why per-event sessions instead of one session per run?

Events come from arbitrary worker threads at arbitrary times; a per-run session
would need thread-affinity management, and a single failed write could poison the
session for every later event. Per-event sessions are stateless, independently
committed, and cheap at this volume. The run-existence lookup — the only stateful
part — is cached explicitly instead.

### Q: What would you do at 100× the volume?

Three steps, in order: a retention/prune job for `workflow_events` (operations, not
code); batching events per node instead of per step if the insert rate matters; and
moving the events table to its own database or an append-only store if the main
transactional database feels the write pressure. The seam design survives all three —
only `_write_sync` changes.

### Q: Why not record events for *every* function call, not just nodes and tools?

Because the requirement is run inspectability, not full profiling. ~30 meaningful
events per run give the agent's timeline and the cost report; per-function tracing
would multiply the volume for no product value. The seam makes adding more later a
one-line call, not a redesign.

---

## 6. Quick-Fire

### Q: Which requirement does this phase satisfy?

F13 — every node, tool call and LLM call inspectable (timing, tokens, cost) — and it
extends N7 (no secrets / no raw prompts in stored telemetry).

### Q: How many lines of production code did the phase add?

One module (`agents/nodes/tracing.py`, the full recorder) plus two inserted lines per
node across three node files. Nothing else moved.

### Q: What is one event row's shape?

`run_id`, `sequence` (assigned in-transaction), `node`, `event_type`
(`node_started` / `node_completed` / `node_failed` / `llm_called` / `tool_called`),
a `payload` JSON of labels only, and optional `duration_ms`, `tokens_in`,
`tokens_out`, `cost_usd` columns.

### Q: What is the worst thing that can happen with this tracer?

A missing event and a WARNING line in the logs. It cannot crash a run, cannot write
to a run that does not exist, cannot store ticket text, prompts or secrets, and
cannot produce duplicate sequence numbers.

### Q: What comes next for the events?

Phase 11's approval and escalation nodes get the same two-line trace points; Phase
13's ticket screen polls `GET /tickets/{id}/events` and renders the replayed
timeline; Phase 14 may add a retention job — no new services either way.