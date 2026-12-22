# Phase 10-5: Infrastructure Design Evolution — Graph Wiring and Run API

## Starting Point: Infrastructure at the End of Phase 10-4

When Phase 10-5 finished Phase 10-4, the infrastructure was:

- **PostgreSQL (or SQLite in demo)** with SQLAlchemy 2 — all tables existed
  (`workflow_runs`, `workflow_events`, `resolution_actions`, `tickets`)
- **Redis / fakeredis** — short-term memory and rate limiting
- **In-memory vector store** — knowledge retrieval
- **LLM provider factory** — `fake` (offline, `DEMO_MODE`) and real providers
- **LangGraph checkpointer** — SQLite `./data/checkpoints.db`, opened per run
- **FastAPI `BackgroundTasks`** — used by ticket routes for audit writes
- **`run_in_threadpool`** — the sync-on-threadpool pattern for DB writes

What Phase 10-5 *added* was the first use of `BackgroundTasks` to run a
multi-second pipeline, the first node-to-node state propagation through a
compiled graph, and the first end-to-end observability path (API → executor →
graph → tracer → events table).

---

## Evolution 1: The Background Execution Model

### What changed

`POST /tickets/{id}/run` is the first route that hands work to a background
task and returns immediately. The pattern:

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant API as POST /tickets/{id}/run
    participant TS as ticket_service
    participant DB as Database
    participant BT as BackgroundTasks
    participant EX as run_workflow_background

    C->>API: POST /tickets/{id}/run
    API->>TS: start_run(ticket_id)
    TS->>DB: INSERT workflow_runs (status=queued)
    TS-->>API: run (id, thread_id)
    API->>BT: add_task(run_workflow_background, run.id, ...)
    API-->>C: 202 {workflow_id, status: queued}
    Note over BT: response sent,<br/>connection released
    BT->>EX: (after response)
    EX->>DB: read ticket, seed state
    EX->>DB: UPDATE run status=running<br/>UPDATE ticket status=in_progress
    EX->>EX: run_workflow_once(state, thread_id)
    EX->>DB: persist state, mark completed<br/>UPDATE ticket status=resolved
```

### The design decision: `BackgroundTasks`, not `asyncio.create_task`

FastAPI's `BackgroundTasks` runs the function *after* the response is sent, on
the same event loop (or a threadpool for sync functions). The alternatives:

| Approach | Pros | Cons |
|----------|------|------|
| `BackgroundTasks` | Built into FastAPI, runs after response, survives the request lifecycle | One task per request, no retry |
| `asyncio.create_task` | Fire-and-forget, concurrent | Task dies if the event loop restarts; no lifecycle hook |
| Celery / RQ | Durable, retry, scale | New dependency, new service, overkill for demo |

`BackgroundTasks` is the smallest change that works: no new dependency, the task
runs after the 202, and a failure is caught by the executor (which never raises).
At scale, the same executor function can be moved to a worker queue without
changing its signature.

### The sync-on-threadpool rule

The executor is a *sync* function (`def`, not `async def`). FastAPI runs sync
background tasks on a threadpool, so the event loop is free while the graph runs.
Every database touch inside the executor is a short sync session:

```python
def _session_factory() -> Session:
    return Session(get_sync_engine())
```

The graph itself is the only awaited part — `run_workflow_once` wraps
`graph.ainvoke` in `asyncio.run`, which runs on the threadpool's event loop.
This matches the ticket routes' pattern and keeps SQLite demo files usable (a
sync engine does not need an async driver).

---

## Evolution 2: State Seeding and the TypedDict Declaration Problem

### What the service seeds

Before the first node runs, the executor seeds four keys into the state:

```python
seed = initial_state(ticket_id, ticket_reference)
seed["workflow_id"] = run_id          # tracer binds events to this run
seed["subject"] = ticket.subject      # nodes read via ticket_text()
seed["body"] = ticket.body
seed["customer_id"] = ticket.customer_id  # customer_context node reads it
```

```mermaid
flowchart LR
    subgraph "Service seeds"
        S["initial_state(ticket_id, ref)<br/>+ workflow_id<br/>+ subject<br/>+ body<br/>+ customer_id"]
    end

    subgraph "SupportState (TypedDict)"
        T["workflow_id: NotRequired[str]<br/>ticket_id: str<br/>ticket_reference: str<br/>customer_id: NotRequired[str | None]<br/>subject: NotRequired[str]<br/>body: NotRequired[str]<br/>classification: NotRequired[...]<br/>..."]
    end

    S -->|"LangGraph merges"| T
    T -->|"only declared keys survive"| N["nodes receive state<br/>with workflow_id intact"]
```

### The bug: undeclared keys are silently stripped

LangGraph's state merging reads the `TypedDict`'s annotations. A key that is
not declared is not carried between nodes — it is stripped at the first merge.
Without `workflow_id: NotRequired[str]` in `SupportState`, the service's seed
value vanishes, `resolve_run_id(state)` returns `""`, every node gets a
`NullTracer`, and zero `workflow_events` rows are written.

The fix is one line per key in the TypedDict. The lesson: **every key the
service seeds must be declared in the state schema**, or LangGraph will silently
drop it.

---

## Evolution 3: The Checkpointer Lifecycle

### How the graph gets its durable state

`run_workflow_once` opens the checkpointer inside the function — not at module
level:

```python
def run_workflow_once(state: SupportState, thread_id: str) -> dict[str, Any]:
    async def _invoke() -> dict[str, Any]:
        async with open_checkpointer() as saver:
            graph = build_graph(checkpointer=saver)
            result = await graph.ainvoke(state, thread_config(thread_id))
            return dict(result)
    return asyncio.run(_invoke())
```

```mermaid
sequenceDiagram
    autonumber
    participant EX as Executor
    participant RWO as run_workflow_once
    participant CK as open_checkpointer
    participant BG as build_graph
    participant LG as graph.ainvoke
    participant DB as checkpoints.db

    EX->>RWO: run_workflow_once(state, thread_id)
    RWO->>CK: async with open_checkpointer() as saver
    CK->>DB: connect, create table if needed
    CK-->>RWO: saver (durable)
    RWO->>BG: build_graph(checkpointer=saver)
    BG-->>RWO: compiled StateGraph
    RWO->>LG: ainvoke(state, thread_config(thread_id))
    loop per node boundary
        LG->>DB: checkpoint write (state snapshot)
    end
    LG-->>RWO: final state dict
    RWO->>CK: exit context (saver closed)
    RWO-->>EX: dict(result)
```

### Why open inside the function

- **Tests can build a shape-only graph** — `build_graph(None)` has no
  checkpointer, no database, no file. The P10-5 graph-shape tests use this.
- **A real run gets a fresh connection** — no stale connections between runs;
  the SQLite file is opened and closed per invocation.
- **Phase 11's resume path** — the approval gate interrupts the graph, the
  human approves, and `resume_workflow` opens the *same* checkpointer on the
  *same* `thread_id` to continue from the interrupt point.

### The `thread_id` convention

`thread_id` is `workflow_runs.thread_id` — a UUID set when the run is created.
It is the same value as `run.id` (the primary key), so the tracer's events and
the checkpointer's state share one identifier. A resumed run finds both its
state and its events under the same UUID.

---

## Evolution 4: The Tracing Path End-to-End

### From node to events table

Every node calls `tracer_for(state)` at the top of its function. The tracer
reads `workflow_id` from the state, resolves the run row, and returns a
`DbTracer` bound to it. Each node lifecycle event, tool call and LLM call is
written to `workflow_events`:

```mermaid
flowchart TB
    subgraph "Node (e.g. troubleshooting)"
        N["async def troubleshooting(state)"] --> TF["tracer = tracer_for(state)"]
        TF --> RI["resolve_run_id(state)<br/>→ state['workflow_id']"]
        RI -->|"found"| DT["DbTracer(run_id)"]
        RI -->|"empty"| NT["NullTracer()"]
    end

    subgraph "DbTracer writes"
        DT --> W1["started(NODE)<br/>→ node_started event"]
        DT --> W2["record_tool_calls(...)"]
        DT --> W3["record_llm(...)"]
        DT --> W4["completed(NODE)<br/>→ node_completed event"]
    end

    subgraph "Database"
        W1 & W2 & W3 & W4 --> SESS["Session(get_sync_engine())"]
        SESS --> RR["WorkflowRunRepository.get(run_id)<br/>resolve once, cache"]
        RR -->|"exists"| AE["WorkflowEventRepository.append_event(...)"]
        RR -->|"missing"| WARN["warning: tracing to an unknown run<br/>skip event"]
        AE --> DB[(workflow_events)]
    end

    subgraph "API"
        DB --> GET["GET /tickets/{id}/events<br/>returns events unchanged"]
    end
```

### The run resolution: once per node, cached

`DbTracer` resolves the run row (`WorkflowRunRepository.get(run_id)`) at the
first event and caches the result (`self._run_resolved`). If the run does not
exist, every subsequent event is skipped with a warning — the tracer never
raises, never fails a run. This is the "losing an event is a bad day, losing a
customer's ticket is not" rule.

### The `get_sync_engine` import pattern

`DbTracer._write_sync` imports `get_sync_engine` *inside the method body*:

```python
def _write_sync(self, ...):
    from backend.app.core.database import get_sync_engine  # inside the method
    with Session(get_sync_engine()) as session:
        ...
```

This means the tracer reads the *current* value of `get_sync_engine` at call
time, not at import time. Tests that patch `database_module.get_sync_engine`
work because the tracer looks it up fresh on every write. This is the same
pattern the tool modules use, and it is what makes the tracer testable without
patching the module's own imports.

---

## Evolution 5: The State Blob and Pydantic Serialisation

### What the run persists

The final state is written to `workflow_runs.state` — a JSON column. The state
carries Pydantic models (`Classification`, `SeverityAssessment`, `RiskAssessment`,
`ResolutionPlan`, etc.), which the stdlib JSON encoder cannot serialise.

The fix is `_jsonable`, which flattens every `BaseModel` with
`model_dump(mode="json")` before persisting:

```python
def _jsonable(state: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for key, value in state.items():
        if isinstance(value, BaseModel):
            out[key] = value.model_dump(mode="json")
        else:
            out[key] = value
    return out
```

```mermaid
flowchart LR
    S["final state dict<br/>{classification: Classification,<br/>severity: SeverityAssessment,<br/>risk: RiskAssessment, ...}"] --> J["_jsonable"]
    J -->|"model_dump(mode='json')"| FLAT["{classification: {category: 'billing', ...},<br/>severity: {level: 'high', ...},<br/>risk: {risk: 'low', ...}, ...}"]
    FLAT --> DB[(workflow_runs.state<br/>JSON column)]
    DB --> GET["GET /tickets/{id}/workflow<br/>shapes from the blob"]
```

Unknown objects (not `BaseModel`, not JSON-safe) fall back to `str` — the blob
is for inspection, not for re-hydration. The graph's state is never read back
from the blob; the checkpointer holds the real state for resume.

---

## Current Infrastructure State After Phase 10-5

```mermaid
flowchart TB
    subgraph "API layer"
        RUN["POST /tickets/{id}/run"] --> CR["create_run<br/>workflow_runs: queued"]
        CR --> BT["BackgroundTasks<br/>(sync, threadpool)"]
        BT --> RET["202 queued"]
    end

    subgraph "Executor (workflow_service.py)"
        BT --> EX["run_workflow_background"]
        EX --> MR["_mark_running<br/>run→running, ticket→in_progress"]
        MR --> RWO["run_workflow_once"]
        RWO --> FIN["_finalise<br/>_jsonable → state blob<br/>run→completed, ticket→resolved"]
    end

    subgraph "Graph (agents/graph.py)"
        RWO --> CK["open_checkpointer<br/>(SQLite ./data/checkpoints.db)"]
        CK --> BG["build_graph(saver)"]
        BG --> G["9 nodes, route order"]
    end

    subgraph "Tracing (agents/nodes/tracing.py)"
        G --> TR["DbTracer per node<br/>(get_sync_engine, threadpool)"]
        TR --> WE["workflow_events rows"]
    end

    subgraph "Polling (frontend)"
        RET -.-> POLL["GET /workflow<br/>GET /events"]
        FIN -.-> POLL
        WE -.-> POLL
    end

    style CK fill:#eef,stroke:#333
    style TR fill:#eef,stroke:#333
```

The infrastructure at this point supports:
- Concurrent runs (each on its own `thread_id`, its own checkpointer state)
- Durable resume (Phase 11's approval gate opens the same checkpointer)
- Full observability (every node, tool and LLM call traced to `workflow_events`)
- Scale-out (the executor function can move to a worker queue without signature
  changes; the checkpointer can switch to Postgres)