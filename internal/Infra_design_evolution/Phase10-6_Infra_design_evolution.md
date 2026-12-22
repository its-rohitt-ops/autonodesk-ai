# Phase 10-6: Infrastructure Design Evolution — Workflow Tracer and Events API

## Starting Point: Infrastructure at the End of Phase 10-4

When Phase 10-6 began, the runtime infrastructure was unchanged from P10-4:

- **FastAPI + SQLAlchemy 2** — `workflow_events` table existed (entity,
  `schema.sql`, baseline migration) with `WorkflowEventRepository.append_event`
  (auto-incrementing per-run sequence) and the read path
  `GET /tickets/{id}/events` → `ticket_service.get_workflow_events`
- **Two SQLite files (or Postgres in cloud)** — `support.db` (domain data via the
  async engine and the sync engine `get_sync_engine()`) and `checkpoints.db`
  (LangGraph checkpointer)
- **The event loop** — nodes run as coroutines under `astream`; any synchronous
  database call inside a node blocks every other in-flight workflow
- **`agents/nodes/tracing.py`** — the seam: `NullTracer` only; `tracer_for` was
  hard-wired to return it
- **`ticket_service.start_run`** — creates the `WorkflowRun` row and writes its id
  as `workflow_id` into the state before the graph starts

So the infrastructure had a *table*, a *reader* and a *call-site contract*, but no
*writer*. This phase added the writer — and the only genuinely new infrastructure
concern was **how to write to the database from async code without blocking the
event loop or ever failing a run**.

---

## Evolution 1: The Blocking-Write Problem

### What we avoided

The naive writer calls SQLAlchemy synchronously inside the node's coroutine:

```python
# NOT BUILT — shown to explain what was rejected
async def started(self, node: str) -> None:
    with Session(get_sync_engine()) as session:   # blocks the loop
        session.add(WorkflowEvent(...))
        session.commit()                          # disk I/O on the event loop
```

On a single-worker FastAPI process this is worse than it sounds: every event write
stalls *every other concurrent workflow*. A full run emits ~25–30 events; with a
5 ms disk each, that is ~150 ms of dead event-loop time per run, multiplied by
concurrency.

```mermaid
flowchart LR
    subgraph "Rejected: inline sync write"
        A[node coroutine] -- "Session.commit()<br/>ON the loop" --> B[(support.db)]
        B -. "all other workflows<br/>wait" .-> C[other coroutines]
    end
```

### The chosen design: threadpool dispatch

`starlette.concurrency.run_in_threadpool` runs each write on anyio's worker threads
— the same pool FastAPI itself uses for sync endpoints:

```python
async def _write(self, node, event_type, payload, **counters) -> None:
    try:
        await run_in_threadpool(
            self._write_sync, node, event_type, payload, **counters
        )
    except Exception:
        logger.warning("tracing an event failed", extra={"run_id": self.run_id})
```

```mermaid
sequenceDiagram
    autonumber
    participant L as Event loop (node coroutine)
    participant P as Anyio threadpool
    participant W as _write_sync (worker thread)
    participant DB as support.db

    L->>P: run_in_threadpool(_write_sync, ...)
    P->>W: dispatch (loop stays free)
    W->>DB: Session → append_event → commit
    DB-->>W: ok
    W-->>L: returns (or the exception is swallowed + logged)
    Note over L: other workflows keep running<br/>during every write
```

No new service, no queue, no broker: the writes piggy-back on the thread pool the
ASGI server already runs. A background *queue* was considered and rejected — at
~30 small rows per run it would add infrastructure (a broker, a consumer, its own
failure modes) to solve a problem the threadpool already solves, and it would make
the events *eventually* consistent, which breaks the UI contract that a node's
`completed` event exists by the time the poller sees the node finish.

---

## Evolution 2: One Connection Strategy Across Two Threads

### The engine question

`_write_sync` opens a short-lived `Session(get_sync_engine())` per event. The sync
engine is the project's existing shared engine (`backend/app/core/database.py`),
not a new one — the tracer creates no engines and disposes none. Per-event sessions
are deliberate:

- A run's events are written from *arbitrary* worker threads; a long-lived session
  would need thread-affinity management for no benefit
- Each event is one small row + commit; SQLite in demo mode handles this easily, and
  Postgres in cloud treats each as an independent transaction — which is the right
  semantics: **a lost event must never roll back its neighbours**

### Thread-safety of the tracer itself

Two details make the object safe when two threads (or a resumed graph and a late
event) touch it:

1. **Run resolution happens once.** The first write asks the database "does this
   `run_id` exist?" and caches the boolean behind a `threading.Lock`
   (`self._run_resolved`). A stale state pointing at a deleted run costs *one*
   failed lookup, not one per event — and the lock makes the check race-free.
2. **Sequencing belongs to the repository.** Event numbers are assigned by
   `WorkflowEventRepository.append_event` inside the write transaction, never by
   the tracer. Two concurrent writers to the same run therefore cannot produce
   duplicate or missing sequence numbers — the database numbers its own rows.

```mermaid
flowchart TB
    T1[DbTracer] --> L["threading.Lock"]
    L --> R["run existence:<br/>resolved once, cached<br/>(_run_resolved: bool | None)"]
    T1 -- "per event" --> S["short-lived Session<br/>(worker thread)"]
    S --> REPO["append_event:<br/>next(sequence) for run_id<br/>assigned in-transaction"]
    REPO --> DB[(workflow_events)]
```

---

## Evolution 3: The Failure-Isolated Observability Path

### Telemetry never raises — enforced at three levels

```mermaid
flowchart TD
    A["tracer_for(state)"] --> B{"workflow_id<br/>valid?"}
    B -- no --> NT[NullTracer]
    B -- yes --> C["try: DbTracer(run_id)<br/>except: NullTracer"]
    C --> D["per method:<br/>try write → except log warning"]
    D --> E{"run resolved?"}
    E -- "first write only" --> F["SELECT run by id<br/>under lock"]
    E -- "no" --> G["warn once, no rows,<br/>no raise, ever"]
    E -- "yes" --> H[write row]
```

| Level | Guard | What it protects against |
|-------|-------|--------------------------|
| Selection | `resolve_run_id` + guarded construction | States without a run (tests, orphans) — they get the no-op tracer |
| Lookup | resolve-once cached under a lock | A deleted/foreign `run_id` — one warning, zero rows, zero raises |
| Write | `try/except` → `logger.warning` per method | Database down, disk full, constraint errors — the run proceeds |

The result is a path where **the worst case is missing telemetry**, visible as a
`WARNING` in the JSON logs with the `run_id` — never a failed ticket. This is F13's
operational contract, and it is testable: the suite injects a raising engine and a
raising tracer and asserts the node still returns its full slice with no errors.

### The privacy path (N7)

```mermaid
flowchart LR
    P[payload dict] --> CL["_clean:<br/>drop None values"]
    CL --> SQ["secret scrubber<br/>(Phase 7 guardrail)"]
    SQ --> DB[(workflow_events.payload<br/>JSON)]
    X[ticket text · prompts · secrets] -. "never enters" .-> CL
```

Only labels, counters and a truncated (200-char) failure reason are stored; the
scrubber stands between any tool result and the row. The table is permanent and
read by `GET /tickets/{id}/events` without further redaction, so the redaction has
to happen *here* — at the producer — and the tests assert the serialized log of a
full run contains neither the ticket body nor a planted secret string.

---

## Current Infrastructure State After Phase 10-6

```mermaid
flowchart TB
    subgraph "Run path"
        API["POST /tickets/{id}/run"] --> WS["workflow_service.start_run<br/>creates WorkflowRun + workflow_id in state"]
        WS --> G[LangGraph astream]
        G --> NODES["9 nodes<br/>(supervisor · investigate · resolution)"]
    end

    subgraph "Tracing path (this phase)"
        NODES -. "started / completed /<br/>record_llm / record_tool_calls" .-> TF[tracer_for]
        TF --> TP["threadpool dispatch<br/>(_write_sync, worker threads)"]
        TP --> REPO[WorkflowEventRepository]
    end

    subgraph "Read path (pre-existing)"
        UI["Ticket screen / API client"] --> EV["GET /tickets/{id}/events"]
        EV --> GWS["ticket_service.get_workflow_events"]
    end

    subgraph "Stores"
        PG[(support.db / Postgres<br/>workflow_runs · workflow_events)]
        CK[(checkpoints.db)]
        RD[(Redis / fakeredis)]
    end

    NODES --> CK
    NODES --> PG
    REPO --> PG
    GWS --> PG
    NODES -.-> RD
```

| Component | Status after P10-6 |
|-----------|--------------------|
| `workflow_events` table | **First writer is live** — `DbTracer` via `append_event` |
| `GET /tickets/{id}/events` | Now returns real rows for production runs; unchanged code |
| `get_sync_engine()` | Shared, unchanged — tracer opens short-lived sessions on it |
| Event loop | No blocking writes — all dispatch through anyio's threadpool |
| Tracing seam | `NullTracer` still exists and is still the default for run-less states |
| New services / ports / env vars | **None** |

---

## What Did NOT Change

- **No new services** — no broker, no queue, no sidecar; the threadpool and the
  existing sync engine do all the work
- **No new tables or migrations** — `workflow_events` and its sequence semantics
  came from the baseline schema
- **No new endpoints** — the events API already existed and is unchanged
- **No change to the checkpointer** — `checkpoints.db`, its `thread_id` scheme and
  its write path are untouched; telemetry and checkpointing are fully independent
- **No node signature changes** — the nine nodes' two-line insertions call the seam
  they already had; no new imports beyond `tracer_for` usage they already made
- **No new environment variables** — the tracer follows `DATABASE_URL` like every
  other component; offline it writes to the same SQLite file the nodes use

Deployment consequence for Phase 14: the same containers, ports and env carry this
phase. The only operational surface added is the `WARNING` log line
("tracing an event failed") — worth a log-based alert later, but nothing to deploy.

---

## Cost and Scaling Notes

- **Per run:** ~25–30 tiny rows (one per node boundary, one per LLM/tool call), each
  an in-transaction insert; on SQLite demo this is negligible, on Postgres it is a
  trickle
- **Latency:** zero added to the event loop; each node awaits its own write, so the
  run's wall time grows by the write time (sub-millisecond local, single-digit ms
  remote) — and that growth is itself visible in the events' timings
- **Growth control:** `workflow_events` grows linearly with runs; the payload is
  bounded (labels + counters + a 200-char truncated reason). A retention policy
  (e.g. prune runs older than N days) is a Phase 14 operations concern, not a code
  concern
- **Concurrency:** sequence assignment is in-transaction in the repository, so
  N concurrent runs never collide; each run's events are an ordered, replayable log

---

## Next Steps for Infrastructure

1. **P10-5 — graph wiring**: the first end-to-end run will fill the table for free —
   every production run carries `workflow_id`, so the tracer needs no further work
2. **P11 — approval and escalation nodes**: add the same two-line trace points
   (`approval_requested` / `approval_resolved` / `error` are already in the event
   name space) as those nodes land
3. **P13 — ticket screen**: poll `GET /tickets/{id}/events` and render the replayed
   timeline; the sequence guarantee is what makes the panel deterministic
4. **P14 — deployment**: no new image or port; optionally add a retention job for
   `workflow_events` and an alert on the tracer's WARNING log