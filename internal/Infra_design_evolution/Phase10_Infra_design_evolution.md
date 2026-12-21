# Phase 10 — Infrastructure Design Evolution

*How the Phase 10 workflow graph is wired, routed and deployed — component by component, with mermaid diagrams, from "six specialists with no route" to a durable, checkpointed graph inside the existing container topology.*

> Phase 10's infrastructure story: **one new dependency, one new file on disk, zero new ports.**
> The graph is library code inside the existing backend process, but it introduces the first piece
> of stateful, long-running execution in the system — and with it the first *lifecycle* question
> (who opens the store, who closes it) and the first *routing* question (which process resumes a
> paused ticket). Everything below is about those two questions.

---

## Starting point — infrastructure after Phase 9

```mermaid
graph TB
    subgraph Host["Developer machine / single container"]
        BE["FastAPI :8000<br/>backend/app · agents/specialists/ · tools/ · memory/ · rag/"]
        DB[(SQLite ./data/support.db<br/>or Postgres)]
        RD[(fakeredis in-process<br/>or Redis :6379)]
        VS[(vector store<br/>in-memory · cache keys in Redis)]
    end
    FE[Next.js :3000] -->|HTTP| BE
    BE --> DB
    BE --> RD
    BE --> VS
    subgraph NotYet["Not built"]
        GR["Workflow graph + route"]
        CKPT["Checkpoint store<br/>(durable pause)"]
    end
    style GR stroke-dasharray: 5 5
    style CKPT stroke-dasharray: 5 5
```

Ports in play are unchanged: **:3000** frontend, **:8000** backend, **:5432** Postgres, **:6379**
Redis. Phase 10 adds **zero new ports and zero new containers**. It adds one Python dependency
(`langgraph-checkpoint-sqlite`) and one file path (`./data/checkpoints.db`), both already named by
`Settings.CHECKPOINT_DB_PATH` from Phase 1.

---

## The component map — what P10-1 adds

```mermaid
graph TD
    subgraph AG["agents/ (P10-1)"]
        ST["state.py<br/>SupportState · merge_usage<br/>merge_errors · merge_nodes<br/>initial_state()"]
        CP["checkpointer.py<br/>thread_id_for() · thread_config()<br/>resolve_checkpoint_path()<br/>get_checkpointer() · open_checkpointer()"]
    end

    SC["backend/app/schemas/workflow.py<br/>AgentState + typed slices (P9-1)"] -->|field types| ST
    CFG["backend/app/core/config.py<br/>Settings.CHECKPOINT_DB_PATH"] -->|default path| CP
    EN["backend/app/models/entities.py<br/>WorkflowRun.thread_id String(64)"] -->|"thread_id_for() mirrors"| CP

    ST --> GR["agents/graph.py (P10-5)"]
    CP --> GR

    style AG fill:#c8e6c9
    style SC fill:#e3f2fd
    style CFG fill:#eceff1
    style EN fill:#eceff1
```

Layering is unchanged and one-directional (CLAUDE.md §4.2): `agents/` imports from
`backend/app/schemas/` and `backend/app/core/config`, never the reverse, and never writes SQL —
the store is reached only through the checkpointer API.

---

## The two stores — one setting, two lifecycles

This is the central infrastructure decision of the sub-task: a **configuration switch with two
different lifecycle models**, not two code paths that drift.

```mermaid
graph TD
    CFG["Settings.CHECKPOINT_DB_PATH"] --> RES["resolve_checkpoint_path()"]
    RES --> Q{"== ':memory:' ?"}

    Q -->|yes| SYNC["get_checkpointer()<br/>synchronous · instant<br/>→ InMemorySaver"]
    Q -->|"file path"| CM["open_checkpointer()<br/>async context manager"]

    SYNC --> MEM[("InMemorySaver<br/>process lifetime<br/>gone on restart")]
    CM --> DRV{"import<br/>langgraph.checkpoint.sqlite.aio"}
    DRV -->|ok| OPEN["AsyncSqliteSaver.from_conn_string(path)<br/>opened ON entry, closed ON exit"]
    DRV -->|ImportError| WARN["log ONE warning<br/>→ InMemorySaver"]
    OPEN --> FILE[("AsyncSqliteSaver<br/>./data/checkpoints.db<br/>survives restart")]
    WARN --> MEM

    MEM --> USE["tests · offline demo<br/>(no disk, no cleanup)"]
    FILE --> USE2["the running app<br/>(pause, resume, restart)"]

    style CFG fill:#eceff1
    style OPEN fill:#c8e6c9
    style MEM fill:#e3f2fd
    style FILE fill:#c8e6c9
    style WARN fill:#fff8e1
```

Why the durable store **must** be a context manager, and not a factory:

```mermaid
sequenceDiagram
    participant R as "graph runner (P10-5)"
    participant C as "open_checkpointer()"
    participant D as "aiosqlite driver"
    participant F as "checkpoints.db"

    R->>C: async with open_checkpointer()
    C->>D: from_conn_string(path)
    D->>F: open connection + setup() tables
    D-->>C: AsyncSqliteSaver (bound to THIS event loop)
    C-->>R: yield saver
    R->>R: graph.ainvoke(state, thread_config(wf_id))
    Note over R,D: every node → one checkpoint write
    R->>C: exit the context
    C->>D: __aexit__
    D->>F: flush + close
```

Constructing the connection binds the **current event loop**. A synchronous factory that did it on
behalf of a caller would bind a loop the caller does not own — the exact class of bug that makes an
async resource work in a test and fail in the server. So the sync factory answers only `:memory:`
and logs a clear warning for a file path; the durable store comes from `open_checkpointer()`, which
is what the graph runner wraps itself in.

---

## Routing — how a ticket reaches the store and back

The run path (CLAUDE.md §4.1). Note the two different reads: the UI reads the *shaped* state, the
graph reads the *stored* checkpoint.

```mermaid
sequenceDiagram
    participant UI as "Next.js :3000"
    participant API as "FastAPI :8000"
    participant WS as "workflow_service"
    participant G as "graph (compiled with checkpointer)"
    participant CK as "checkpointer store"
    participant DB as "support.db"

    UI->>API: POST /tickets/{id}/run
    API->>WS: create_run()
    WS->>DB: INSERT workflow_runs (thread_id = wf_id)
    WS-->>API: 202 {workflow_id}
    API-->>UI: 202
    API->>G: BackgroundTasks → ainvoke(initial_state, thread_config(wf_id))

    loop every node
        G->>CK: put checkpoint (thread_id = wf_id)
        CK-->>G: ok
    end

    UI->>API: GET /tickets/{id}/workflow (every 2 s)
    API->>CK: aget_tuple(thread_config(wf_id))
    CK-->>API: checkpoint values
    API-->>UI: shaped WorkflowState (never raw state)

    G->>G: human_approval → interrupt()
    G->>CK: store paused state
    G-->>WS: pause
    Note over CK: survives for hours, or across a restart
```

Two routing invariants:

1. **`thread_id` == `workflow_runs.thread_id`.** `thread_id_for(workflow_id)` returns the workflow
   id directly, matching the unique `String(64)` column. The original run and its resume derive the
   same key by construction — there is no separate identity to keep in sync.
2. **The store's keys never leave the backend.** `GET /tickets/{id}/workflow` returns the shaped
   `WorkflowState` from `backend/app/schemas/ticket.py`; `thread_id` is checkpointer internals and
   is never serialised (contract §5).

---

## The resume path — why the file has to be a file

```mermaid
sequenceDiagram
    participant UI as "Next.js :3000"
    participant API as "FastAPI :8000"
    participant AS as "approval_service"
    participant CK as "AsyncSqliteSaver"
    participant G as "graph"

    UI->>API: POST /approvals/{id}/approve
    API->>AS: decide()
    AS->>CK: reopen from ./data/checkpoints.db
    AS->>G: ainvoke(Command(resume=…), thread_config(wf_id))
    G->>CK: read the stored checkpoint
    CK-->>G: state as it was at the interrupt
    G->>G: execute_resolution → ticket_summary → memory_update
    G->>CK: final checkpoint
```

This is the diagram that justifies the whole sub-task. A refund approval can wait two days. The
only way a process can honour that is to write the ticket's position to disk and forget about it —
and the only way to *trust* that is to have written it after **every** node, not at selected
points. The checkpointer is compiled into the graph (P10-5) so no node author can forget.

---

## Deployment — where the checkpoint file lives

```mermaid
graph TB
    subgraph Dev["Development (default)"]
        BE1["uvicorn :8000"] --> F1[("./data/checkpoints.db<br/>git-ignored")]
        BE1 --> D1[("./data/support.db")]
    end

    subgraph Test["Tests / CI"]
        BE2["pytest"] --> M1[("InMemorySaver<br/>CHECKPOINT_DB_PATH=:memory:<br/>set per test by conftest")]
    end

    subgraph Prod["Containers (Phase 13)"]
        BE3["backend container"] --> F2[("checkpoints volume<br/>or Postgres-backed store")]
        BE3 --> D2[(Postgres :5432)]
    end

    style Dev fill:#e3f2fd
    style Test fill:#c8e6c9
    style Prod fill:#fff8e1
```

| Environment | `CHECKPOINT_DB_PATH` | Store | Why |
|---|---|---|---|
| Tests | `:memory:` (set per-test in `conftest.py`) | `InMemorySaver` | no disk I/O, no cleanup, deterministic |
| Development | `./data/checkpoints.db` | `AsyncSqliteSaver` | durable, zero setup, git-ignored |
| Containers | a mounted volume path | `AsyncSqliteSaver` | survives container restart; volume, not image |

`.gitignore` already covers this: `data/`, `*.db`, `*.db-journal`, `*.db-wal`, `*.db-shm`. **No
`.gitignore` change was needed for P10-1** — the checkpoint file falls inside rules written in
Phase 2.

One honest limitation, stated rather than hidden: a SQLite checkpoint file is per-container. It is
correct for one backend instance (the demo, the container topology in Phase 13 as drawn), and it
would need a shared store (Postgres) before running more than one backend replica behind a load
balancer. That is a Phase 13 concern, and the switch is exactly one setting.

---

## The dependency direction — what P10-1 is allowed to touch

```mermaid
graph TD
    subgraph MAY["agents/ may import"]
        SC["backend/app/schemas/workflow.py<br/>(field types)"]
        CF["backend/app/core/config.py<br/>(CHECKPOINT_DB_PATH)"]
        LG["langgraph.checkpoint.*<br/>(the store)"]
    end
    subgraph MUST_NOT["agents/ must NOT"]
        SQL["write SQL directly (§4.2)"]
        HTTP["talk HTTP"]
        RAW["expose thread_id to the API"]
    end
    ST["agents/state.py"] --> SC
    CP["agents/checkpointer.py"] --> CF
    CP --> LG
    ST -.->|forbidden| SQL
    CP -.->|forbidden| RAW
    style MAY fill:#e8f5e9
    style MUST_NOT fill:#ffebee
```

---

## End state — the topology at the end of Phase 10

```mermaid
graph TB
    FE["Next.js :3000"] -->|"HTTP + Bearer JWT"| BE["FastAPI :8000"]

    subgraph BEIN["backend process"]
        API["api/tickets.py<br/>run · workflow · events"]
        GR["agents/graph.py<br/>12 nodes · compiled with checkpointer"]
        ST["agents/state.py<br/>SupportState"]
        CP["agents/checkpointer.py"]
        TR["tracer (P10-6)"]
        AG["Phase 9 specialists"]
    end

    subgraph Stores["Data stores"]
        DB[(support.db)]
        CK[(checkpoints.db<br/>per thread_id)]
        RD[(Redis / fakeredis)]
        LLM["LLM provider<br/>fake by default"]
    end

    API --> GR
    API --> CP
    GR --> ST
    GR --> CP
    GR --> AG
    GR --> TR
    AG --> LLM
    CP --> CK
    TR --> DB
    API --> DB
    BE --> RD

    style BEIN fill:#e8f5e9
    style Stores fill:#e3f2fd
```

| Added in Phase 10 | Cost |
|---|---|
| `langgraph-checkpoint-sqlite` dependency | one package, lazily imported |
| `./data/checkpoints.db` | one file, git-ignored, already inside `data/` |
| New ports | **zero** |
| New containers | **zero** |
| New environment variables | **zero** — `CHECKPOINT_DB_PATH` existed since Phase 1 |