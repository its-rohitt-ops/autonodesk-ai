# Phase 10-6: Project System Design Evolution — Workflow Tracer and Events API

## Phase Entry Point: After Phase 10-4 (Resolution and Risk Nodes)

When Phase 10-6 began, the project had:
- Nine graph nodes across `supervisor.py`, `investigate.py` and `resolution.py`, each
  returning its typed slice and appending to `completed_nodes`
- A `tracing.py` module from P9/P10-1 that was a **seam only**: `tracer_for(state)`
  always returned a `NullTracer`, and nodes already called `tracer.started`,
  `tracer.completed` and `record_llm` on it — so the call sites existed, recording
  nothing
- The `workflow_events` table and `WorkflowEventRepository.append_event` (auto
  sequence), plus the read API `GET /tickets/{id}/events` (`ticket_service
  .get_workflow_events`) — a consumer with an empty table
- `ticket_service.start_run`, which creates a `WorkflowRun` row and writes its id
  into the state as `workflow_id` before the graph starts
- The F13 requirement ("every node, tool call and LLM call inspectable") and the N7
  constraint ("no secrets in memory notes", extended here to event payloads)

The phase's job was narrow and well-defined: fill in the seam. Turn `NullTracer` into
a real recorder that writes `workflow_events` rows, without changing a single node
signature, the state contract, or the events API.

---

## Design Iteration 1: Write From the Node, Inline

### What we started with

The most direct reading of "record every event" is to have each node write its own
events:

```python
async def understand_ticket(state) -> dict:
    classification = await supervisor.classify(...)
    with Session(engine) as session:
        session.add(WorkflowEvent(run_id=state["workflow_id"],
                                  node="understand_ticket",
                                  event_type="node_completed", ...))
        session.commit()
    return {"classification": classification, ...}
```

```mermaid
flowchart LR
    N[Node code] -- "opens Session,<br/>builds row inline" --> DB[(workflow_events)]
    N -- returns --> S[Typed slice]
```

### Problems with this design

1. **Nine copies of the write** — every node would re-implement session handling,
   payload shaping and error handling; one node forgetting `try/except` breaks the
   "telemetry never raises" rule for the whole run
2. **Blocking writes on the event loop** — nodes are `async`; a synchronous database
   commit inside a node stalls every other in-flight workflow
3. **Payload privacy is unenforced** — with nine ad-hoc writers, one node dumping its
   state "for debuggability" leaks ticket text into a permanent table (N7)
4. **No off-switch** — tests run nodes directly, without a run row; inline writes
   would either crash on a missing `workflow_id` or write orphan rows

---

## Design Iteration 2: One Tracer Object, Async Methods

### The first refinement

Centralise the writing in a single object the nodes already talk to — the tracer:

```python
class DbTracer:
    def __init__(self, run_id: str):
        self.run_id = run_id

    async def started(self, node: str) -> None:
        await self._write(node, "node_started", {})
```

The nodes' existing calls (`tracer.started`, `tracer.completed`, `record_llm`) keep
their exact shape; only the class behind `tracer_for` changes.

```mermaid
flowchart TB
    T[tracer_for(state)] --> D[DbTracer]
    subgraph Nodes
        A[understand_ticket] --> T
        B[knowledge_retrieval] --> T
        C[execute_resolution] --> T
    end
    D -- "_write(node, type, payload)" --> DB[(workflow_events)]
```

### Problems with this design

1. **Still blocking** — `async def` around a synchronous SQLAlchemy commit is a
   coroutine that blocks the loop; the "async" signature hides the problem rather
   than fixing it
2. **A run-id-less state still gets a tracer** — in node tests, `state["workflow_id"]`
   is absent; an unguarded `DbTracer` either raises on every write or writes orphan
   rows, and the existing seam tests start failing
3. **No lookup guard** — writing events for a `run_id` that does not exist (stale
   state, wrong database) fails once *per event* — ten events, ten identical errors
4. **Counters buried in the payload** — tokens and cost inside the JSON payload make
   "what did this run cost?" a JSON-scraping query

---

## Design Iteration 3: Selector + Worker Thread + Dedicated Columns (the chosen approach)

### The key insight

Three separable decisions, each in one place:

**1. Selection** — `tracer_for(state)` is the only place that decides *whether* to
record. It reads the run's identity card:

```python
def tracer_for(state) -> BaseTracer:
    run_id = resolve_run_id(state)   # str → stripped; anything else → ""
    if not run_id:
        return NullTracer()          # tests, direct node calls, orphan states
    try:
        return DbTracer(run_id)
    except Exception:
        return NullTracer()          # construction must never raise either
```

A state without a valid `workflow_id` — which is every test that runs a node directly
— silently gets the no-op tracer, so **no existing test needed a change**.

**2. Writing** — `DbTracer` never blocks the loop and never raises:

```python
async def _write(self, node, event_type, payload, **counters) -> None:
    try:
        await run_in_threadpool(self._write_sync, node, event_type, payload, **counters)
    except Exception:
        logger.warning("tracing an event failed", ...)   # telemetry never raises
```

`_write_sync` opens a short-lived `Session(get_sync_engine())` on a worker thread;
the run's existence is resolved **once** and cached behind a lock, so a dead run id
costs one failed lookup, not one per event.

**3. Shape** — usage counters land on their own columns via small coercers that map
missing values to `None`, never to fake zeros:

```python
row = WorkflowEvent(run_id=..., node=..., event_type=...,
                    payload=_clean(payload),          # drops None values
                    tokens_in=_int_or_none(usage.get("prompt_tokens")),
                    tokens_out=_int_or_none(usage.get("completion_tokens")),
                    cost_usd=_float_or_none(usage.get("estimated_cost_usd")),
                    duration_ms=...)
```

```mermaid
flowchart TB
    subgraph "Selection (one place)"
        TF["tracer_for(state)"] --> RI["resolve_run_id:<br/>workflow_id str → stripped<br/>else → ''"]
        RI -- "no identity card" --> NT[NullTracer<br/>existing tests unaffected]
        RI -- "identity card" --> DT[DbTracer(run_id)]
    end

    subgraph "Nodes (unchanged call sites)"
        N["9 nodes across<br/>supervisor / investigate / resolution<br/>tracer.started → record_llm → completed"]
    end

    N --> TF

    subgraph "Writing (safe by construction)"
        DT -- "run_in_threadpool" --> WS["_write_sync in worker thread"]
        WS -- "run resolved once,<br/>cached under a lock" --> REPO["WorkflowEventRepository<br/>.append_event (auto sequence)"]
        REPO --> DB[(workflow_events)]
        WS -. "any exception" --> WARN["logger.warning<br/>never raises"]
    end
```

### Why this design works better

| Concern | Inline writes | Async-only tracer | Selector + threadpool + columns |
|---------|---------------|-------------------|---------------------------------|
| Event loop | Blocked per event | Still blocked (sync commit in coroutine) | Writes run off the loop |
| Telemetry never raises | Enforced 9× by hand | One place, but no run guard | Swallowed + logged in one place; construction itself guarded |
| Tests / orphan states | Orphan rows or crashes | Failures in every node test | NullTracer chosen by identity card — zero test edits |
| Cost reporting | JSON scraping | JSON scraping | `tokens_in/out`, `cost_usd` columns |
| Privacy (N7) | 9 places to leak | 1 place, unenforced | `_clean` + scrubber + payload contract in one module |

---

## Design Iteration 4: Sub-task Wiring — Which Nodes Print Which Slips

### Sub-task P10-6a — the tracer module

`agents/nodes/tracing.py` grew from a seam to the full recorder. Its public surface
is deliberately small: `NullTracer`, `DbTracer`, `resolve_run_id`, `tracer_for`, the
event-name constants (`node_started`, `node_completed`, `node_failed`, `tool_called`,
`llm_called`) — the last two deliberately named to match the event feed the API
contract already publishes, so producer and consumer agree without a new interface.

```mermaid
flowchart LR
    subgraph "tracing.py"
        NT[NullTracer<br/>no-op, swallows everything]
        DT[DbTracer<br/>worker-thread writes]
        RI[resolve_run_id]
        TF[tracer_for]
        C["constants: node_started /<br/>node_completed / node_failed /<br/>tool_called / llm_called"]
    end
    TF --> RI
    TF --> NT
    TF --> DT
    DT --> C
```

### Sub-task P10-6b — the nine call sites

Each of the nine nodes already called `tracer.started(node)` and (for LLM-backed
stations) `record_llm`; the phase added exactly one `await tracer.completed(node)`
after each station's last recorded action — two inserted lines per node, no wrappers,
no signature changes:

```mermaid
flowchart TB
    subgraph "Supervisor nodes"
        U["understand_ticket<br/>started → record_llm → completed"]
        CS["classify_severity<br/>started → record_llm → completed"]
        TS["ticket_summary<br/>started → record_llm → completed"]
    end
    subgraph "Investigate nodes"
        CC["customer_context<br/>started → completed<br/>(no LLM call)"]
        KR["knowledge_retrieval<br/>started → record_llm → completed"]
        TR["troubleshooting<br/>started → record_llm → completed"]
    end
    subgraph "Resolution nodes"
        RP["resolution_planning<br/>started → record_llm → completed"]
        RC["risk_check<br/>started → completed"]
        ER["execute_resolution<br/>started → record_tool_calls →<br/>record_llm → completed"]
    end
```

`execute_resolution` is the richest run: it records each tool attempt through the
registry path (including the approval-gate refusals), then the planning LLM call, so
the audit trail of "what was attempted and what was refused" is complete — the data
Phase 11's approval screen will replay.

---

## Design Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Recorder selection | `tracer_for` reads `state["workflow_id"]`; absent/malformed → `NullTracer` | One decision point; existing node tests pass unmodified; orphan states can never write rows |
| Write path | `run_in_threadpool` around a short-lived sync session | Nodes stay responsive; a slow database slows the log, never the workflow |
| Failure policy | Every public method swallows and `logger.warning`s; `tracer_for` construction is guarded too | F13's "telemetry never raises" — enforced in one module, not nine call sites |
| Run resolution | Checked once per tracer, cached under a `threading.Lock` | A dead run id costs one failed lookup, not one per event; safe if two threads race |
| Counters | `tokens_in/tokens_out/cost_usd/duration_ms` columns via `None`-preserving coercers | Cost per run is a plain query; missing data stays missing, never a fake zero |
| Sequence numbers | Delegated to `WorkflowEventRepository.append_event` | The repository already numbers per run; the tracer must not race its own numbering |
| Event names | `tool_called` / `llm_called`, matching `build_workflow_event` in `ticket_service` | Producer and the existing `GET /tickets/{id}/events` consumer agree without a new contract |
| Payload hygiene | `_clean` drops `None` values; labels and counters only; `node_failed` reason truncated to 200 chars | N7: the table is permanent; ticket text and prompts never enter it; one runaway reason cannot bloat the table |
| Wiring style | Two direct lines per node (`await tracer.started(...)` / `await tracer.completed(...)`), no wrapper functions | A wrapper would hide the telemetry contract; the direct call makes every node's trace points grep-visible |

---

## Final Architecture: What We Delivered

```mermaid
flowchart TB
    SVC["ticket_service.start_run<br/><i>creates WorkflowRun,<br/>writes workflow_id into state</i>"]

    subgraph "Graph (9 nodes, P10-2/3/4)"
        N1[understand_ticket] --> N2[classify_severity] --> N3[ticket_summary]
        N4[customer_context] --> N5[knowledge_retrieval] --> N6[troubleshooting]
        N7[resolution_planning] --> N8[risk_check] --> N9[execute_resolution]
    end

    SVC --> N1

    subgraph "agents/nodes/tracing.py (this phase)"
        TF["tracer_for(state)"]
        NT[NullTracer]
        DT["DbTracer<br/><i>run resolved once · lock-guarded<br/>worker-thread writes · never raises</i>"]
        TF --> NT
        TF --> DT
    end

    N1 & N2 & N3 & N4 & N5 & N6 & N7 & N8 & N9 -. "started / completed /<br/>record_llm / record_tool_calls" .-> TF

    DT -- "run_in_threadpool → Session" --> REPO[WorkflowEventRepository.append_event]
    REPO --> DB[(workflow_events<br/>sequence · node · event_type ·<br/>payload · tokens · cost)]

    DB -- "GET /tickets/{id}/events" --> UI["Ticket screen timeline<br/>(Phase 13)"]
```

### Key metrics

| Metric | Value |
|--------|-------|
| New/changed production code | `tracing.py` (seam → full recorder) + 9 two-line insertions across three node files |
| Nodes wired with trace points | 9 (all of supervisor, investigate, resolution) |
| Event types produced | `node_started`, `node_completed`, `node_failed`, `llm_called`, `tool_called` |
| New tests (`test_tracing.py`) | 13 — selection, writes, column mapping, truncation, privacy, failure safety |
| Existing tests changed | 1 retitled seam test — all other tests untouched and passing |
| Full suite | 889 passed |
| Blocking calls on the event loop | 0 (every write goes through `run_in_threadpool`) |

---

## Lessons Learned

1. **A seam earns its keep when filling it requires zero call-site changes** — the
   nodes had called the tracer since P10-1; the phase only changed what stood behind
   `tracer_for`. The nine node files gained two lines each; no signature, state key
   or test fixture moved.
2. **"Never raises" must be enforced in one place** — putting the `try/except` in
   every node would have been nine chances to forget it. One guarded module makes the
   guarantee auditable: read `tracing.py`, see that every exit swallows.
3. **An identity check beats a null check** — selecting on `workflow_id` presence
   (not on "am I in a test?") gives one honest rule for production, tests and orphan
   states alike, and it is the service that owns the identity card.
4. **Counters belong on columns** — the difference between a payload JSON the team
   *can* query and a cost report the business actually reads. And `None` (unknown)
   must stay distinguishable from `0` (free), or the metrics lie.
5. **Match the producer to the consumer's existing contract** — naming the events
   `tool_called`/`llm_called` because `build_workflow_event` already published those
   names meant the events API and the future frontend timeline needed no new
   interface at all.

---

## Next Phase: P10-5 (Graph Wiring and Run API)

With the recorder live, P10-5's end-to-end runs will fill the events table for free —
every production run now carries a `workflow_id`, so the first integrated graph will
emit its full timeline without further tracing work. Phase 11's `human_approval` and
escalation nodes will get their trace points the same two-line way, and Phase 13's
ticket screen will read what this phase writes through the already-built
`GET /tickets/{id}/events` endpoint.