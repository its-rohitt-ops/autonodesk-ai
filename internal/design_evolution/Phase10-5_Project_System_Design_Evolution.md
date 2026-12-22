# Phase 10-5: Project System Design Evolution — Graph Wiring and Run API

## Phase Entry Point: After Phase 10-4 (Resolution and Risk Nodes)

When Phase 10-5 began, the project had:
- Nine node functions (P10-2…P10-4), each tested, each writing its own state slice
- The `SupportState` TypedDict with reducers for `errors`, `completed_nodes`, `token_usage`
- The checkpointer (P10-1) — SQLite `./data/checkpoints.db`, one row per node boundary
- The tracer seam (P10-2/P10-6) — `DbTracer` writes `workflow_events`, `NullTracer` fallback
- `POST /tickets/{id}/run` creating a `workflow_runs` row and returning 202 — but running no graph
- `GET /tickets/{id}/workflow` and `GET /tickets/{id}/events` — endpoints that read rows nothing wrote

The graph was the missing link: wire the nodes into one route, run it in the
background, persist the result, and make every step observable.

---

## Design Iteration 1: Run the Graph Synchronously in the Route

### What we started with

The most direct approach: call the graph inside the route handler, wait for it,
then return the result.

```python
@router.post("/{ticket_id}/run")
async def run_route(ticket_id: str, ...):
    run = ticket_service.start_run(ticket_id)
    state = initial_state(ticket_id, reference)
    final = run_workflow_once(state, run.thread_id)   # blocks the request
    ticket_service.finalise(run.id, final)
    return {"workflow_id": run.id, "status": "completed"}
```

```mermaid
sequenceDiagram
    participant C as Client
    participant API as POST /run
    participant G as Graph (ainvoke)
    participant DB as Database

    C->>API: POST /tickets/{id}/run
    API->>G: run_workflow_once(state, thread_id)
    Note over G: 9 nodes, LLM calls,<br/>tool calls — seconds
    G-->>API: final state
    API->>DB: write state, mark completed
    API-->>C: 200 completed
```

### Problems with this design

1. **The HTTP connection is held for seconds** — the agent's browser waits; a
   proxy or load balancer may time out the request
2. **No 202 semantics** — the contract (§3.8) says the route returns 202 "queued",
   not 200 "completed"; the client polls `/workflow`
3. **A crash mid-run kills the response** — the client gets a 500, not a recorded
   error
4. **No background resilience** — one slow LLM provider blocks every concurrent run

---

## Design Iteration 2: Background Task With No State Declaration

### The first refinement

Move the graph to a `BackgroundTasks` job. The route returns 202 immediately;
the executor runs after the response.

```python
@router.post("/{ticket_id}/run")
async def run_route(ticket_id: str, background_tasks: BackgroundTasks, ...):
    run = ticket_service.start_run(ticket_id)
    background_tasks.add_task(run_workflow_background, run.id, ticket_id, ...)
    return JSONResponse(status_code=202, content={...})
```

```mermaid
sequenceDiagram
    participant C as Client
    participant API as POST /run
    participant BG as BackgroundTasks
    participant EX as run_workflow_background
    participant G as Graph

    C->>API: POST /tickets/{id}/run
    API->>BG: add_task(run_workflow_background, ...)
    API-->>C: 202 queued
    BG->>EX: (after response)
    EX->>G: run_workflow_once(seed, thread_id)
    G-->>EX: final state
    EX->>EX: persist state, mark completed
```

### Problems with this design

1. **`workflow_id` silently stripped** — the service seeds
   `seed["workflow_id"] = run_id`, but `SupportState` (the TypedDict LangGraph
   reads) does not declare `workflow_id`. LangGraph's state merging only carries
   declared keys, so the value vanishes before the first node runs. Every node's
   `tracer_for(state)` gets `""` → `NullTracer` → zero events written.
2. **Pydantic models in the state blob** — the final state carries `Classification`,
   `SeverityAssessment`, `RiskAssessment` etc. The `JSON` column serialises with
   the stdlib encoder, which raises `TypeError` on a Pydantic model.
3. **No ticket status transition** — the run completes but the ticket stays
   `new`; the agent sees a completed run on an untouched ticket.

---

## Design Iteration 3: Declare the Seed Keys, Flatten the Models (the chosen approach)

### The key fixes

Three changes make the executor work end-to-end:

**Fix 1 — Declare the seed keys in `SupportState`:**

```python
class SupportState(TypedDict, total=False):
    workflow_id: NotRequired[str]       # ← was missing; tracer needs it
    ticket_id: str
    ticket_reference: str
    customer_id: NotRequired[str | None] # ← nodes read it
    subject: NotRequired[str]           # ← ticket_text() reads it
    body: NotRequired[str]              # ← ticket_text() reads it
    ...
```

Without `workflow_id` declared, LangGraph strips it; the tracer gets a
`NullTracer` and writes nothing. This was the root cause of the "no events" bug.

**Fix 2 — Flatten Pydantic models before persisting:**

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

**Fix 3 — Move the ticket on success:**

```python
def _finalise(run_id, ticket_id, state, error):
    if error is None:
        runs.update_state(run_id, _jsonable(state))
        runs.mark_finished(run_id)
        if ticket.status == TicketStatus.IN_PROGRESS:
            ticket.status = TicketStatus.RESOLVED
```

```mermaid
flowchart TB
    subgraph "Route (returns 202 immediately)"
        R["POST /tickets/{id}/run"] --> CR["create_run → workflow_runs row<br/>status=queued"]
        CR --> BT["BackgroundTasks.add_task<br/>run_workflow_background"]
        BT --> RET["return 202 {workflow_id, status: queued}"]
    end

    subgraph "Executor (runs after the response)"
        EX["run_workflow_background"] --> SEED["seed state:<br/>workflow_id, subject, body, customer_id"]
        SEED --> MR["_mark_running:<br/>run queued→running<br/>ticket new→in_progress"]
        MR --> RUN["run_workflow_once(state, thread_id)<br/>graph.ainvoke on checkpointer"]
        RUN --> FIN["_finalise:<br/>persist state (jsonable),<br/>run → completed,<br/>ticket → resolved"]
    end

    subgraph "Tracer (per node)"
        NODE["each node"] --> TF["tracer_for(state)<br/>reads workflow_id"]
        TF --> DT["DbTracer(run_id)"]
        DT --> EV["workflow_events rows:<br/>node_started, node_completed,<br/>tool_called, llm_called"]
    end

    RET -.-> EX
    RUN -.-> NODE
```

### Why this design works better

| Concern | Iteration 1 (sync) | Iteration 2 (background, no declare) | Iteration 3 (declared + flattened) |
|---------|--------------------|---------------------------------------|-------------------------------------|
| HTTP connection | Held for seconds | Released immediately | Released immediately |
| 202 contract | Violated (200) | Correct | Correct |
| Events written | N/A | Zero — `workflow_id` stripped | Every node, tool, LLM call |
| State blob | Crash (TypeError) | Crash (TypeError) | JSON-safe via `_jsonable` |
| Ticket status | Updated | Stuck at `new` | `in_progress` → `resolved` |
| Failure recording | 500 to client | Error recorded | Error recorded, ticket preserved |

---

## Design Iteration 4: The Graph Shape and the One Branch

### Wiring the route

The graph is one `StateGraph` with nine nodes and one conditional branch:

```mermaid
flowchart LR
    START --> UT[understand_ticket]
    UT --> CS[classify_severity]
    CS --> CC[customer_context]
    CC --> KR[knowledge_retrieval]
    KR --> TS[troubleshooting]
    TS --> RP[resolution_planning]
    RP --> RC[risk_check]
    RC --> RAR{route_after_risk}
    RAR --> ER[execute_resolution]
    ER --> TSUM[ticket_summary]
    TSUM --> END_((END))

    style RAR fill:#f9f,stroke:#333
```

`route_after_risk` is the single decision point. Today it always returns
`execute_resolution` — the `human_approval` and `escalation` nodes are Phase 11.
But the function exists, reads the `RiskAssessment`, and the P11-1 change is to
replace one `return` with a proper `if/elif`:

```python
def route_after_risk(state: SupportState) -> str:
    risk = state.get("risk")
    level = getattr(risk, "risk", None)
    if level in ("high", "medium"):
        logger.info("risk branch deferred to Phase 11; resolving anyway", ...)
    return NODE_EXECUTE_RESOLUTION
```

### Node registration: by reference, never re-decorated

Each node is added to the graph by its function reference — the node modules own
their ids, state merges and tracing. The graph module owns only the wiring and the
one branch. This is what keeps the nine nodes independently testable: each can be
invoked directly (as the P10-2…P10-4 tests do) without the graph, and the graph
adds no behaviour of its own.

```mermaid
flowchart TB
    subgraph "agents/graph.py (wiring only)"
        BG["build_graph(checkpointer)"]
        RAR["route_after_risk(state)"]
        RWO["run_workflow_once(state, thread_id)"]
    end

    subgraph "agents/nodes/ (behaviour)"
        N1["understand_ticket"]
        N2["classify_severity"]
        N3["customer_context"]
        N4["knowledge_retrieval"]
        N5["troubleshooting"]
        N6["resolution_planning"]
        N7["risk_check"]
        N8["execute_resolution"]
        N9["ticket_summary"]
    end

    BG -->|"add_node(NODE, fn)"| N1 & N2 & N3 & N4 & N5 & N6 & N7 & N8 & N9
    BG -->|"add_conditional_edges"| RAR
    RWO -->|"open_checkpointer + ainvoke"| BG
```

### The checkpointer lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant EX as run_workflow_background
    participant CK as open_checkpointer
    participant BG as build_graph
    participant LG as graph.ainvoke
    participant DB as checkpoints.db

    EX->>CK: async with open_checkpointer() as saver
    CK->>DB: connect / create table
    CK-->>EX: saver (durable)
    EX->>BG: build_graph(checkpointer=saver)
    BG-->>EX: compiled graph
    EX->>LG: ainvoke(state, thread_config(thread_id))
    loop per node
        LG->>DB: checkpoint write (state at node boundary)
    end
    LG-->>EX: final state dict
    EX->>CK: exit context (saver closed)
```

The checkpointer is opened *inside* `run_workflow_once` — not at module level —
so a test can build a shape-only graph (`build_graph(None)`) without touching the
database, and a real run gets a fresh connection per invocation. The `thread_id`
is the run's UUID, so Phase 11's approval gate can resume on the same thread.

---

## Current System Design After Phase 10-5

```mermaid
flowchart TB
    subgraph "API layer"
        RUN["POST /tickets/{id}/run"] --> CS["create_run<br/>workflow_runs: queued"]
        CS --> BT["BackgroundTasks"]
        BT --> RET["202 {workflow_id, status: queued}"]
    end

    subgraph "Executor (workflow_service)"
        BT --> EX["run_workflow_background"]
        EX --> MR["_mark_running<br/>run: running<br/>ticket: in_progress"]
        MR --> SEED["seed state<br/>workflow_id, subject, body, customer_id"]
        SEED --> RWO["run_workflow_once"]
        RWO --> FIN["_finalise<br/>run: completed<br/>ticket: resolved<br/>state: jsonable"]
    end

    subgraph "Graph (agents/graph.py)"
        RWO --> BG["build_graph(checkpointer)"]
        BG --> G["9 nodes in route order"]
        G --> RAR["route_after_risk<br/>→ execute_resolution"]
    end

    subgraph "Observability"
        G --> TR["DbTracer per node<br/>(workflow_id from state)"]
        TR --> WE["workflow_events:<br/>node_started, node_completed,<br/>tool_called, llm_called"]
    end

    subgraph "Polling"
        RET -.-> POLL["GET /tickets/{id}/workflow<br/>GET /tickets/{id}/events"]
        FIN -.-> POLL
        WE -.-> POLL
    end

    style RAR fill:#f9f,stroke:#333
    style TR fill:#eef,stroke:#333
```