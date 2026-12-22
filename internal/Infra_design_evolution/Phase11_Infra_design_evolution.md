# Phase 11 — Approval and Escalation: Infra Design Evolution

## Context

Phase 11 introduces **pause/resume** into the workflow — a new infra challenge. The graph now stops mid-execution, stores its state, waits for a human decision (possibly minutes or hours later), then resumes. This requires durable state storage (the checkpointer), an API to accept the decision, and a background worker to resume the graph.

---

## Starting point: Phase 10 infra

Phase 10 had:

- **FastAPI** serving the REST API on port 8000.
- **SQLite** (demo) or **PostgreSQL** (cloud) storing tickets, runs, events.
- **Background tasks** running the graph synchronously inside the request handler (via `BackgroundTasks`).
- **In-memory fakeredis** (demo) or **Redis** (cloud) for short-term memory.

No pause/resume — every run completed or errored within seconds.

---

## P11-1 · Checkpointer store

**What changed:** The graph now uses a **checkpointer** (SQLite or Postgres) to store intermediate state when a node calls `interrupt()`.

```mermaid
graph LR
    subgraph Backend Process
        API[FastAPI API]
        WF[Workflow Service]
        Graph[LangGraph Graph]
    end
    subgraph Storage
        DB[(SQLite / Postgres)]
        CP[(Checkpointer Store)]
    end
    API --> WF
    WF --> Graph
    Graph -->|save state| CP
    CP -->|resume state| Graph
    Graph --> DB
```

*P11-1: the checkpointer stores the graph state when `interrupt()` fires, and restores it when `Command(resume=...)` arrives.*

**Design rule:** The checkpointer is a separate SQLite file (`data/checkpoints.db`) or a Postgres table. It stores the full `SupportState` dict, keyed by `thread_id` (the workflow UUID). When the graph pauses, the checkpointer writes; when it resumes, the checkpointer reads.

---

## P11-2 · Approval API and resume worker

**What changed:** New API endpoints `POST /approvals/{id}/approve` and `POST /approvals/{id}/reject`. When called, they trigger `resume_workflow_background(run_id, ticket_id, decision)`, which resumes the paused graph in a background task.

```mermaid
sequenceDiagram
    participant UI as Support Agent
    participant API as FastAPI
    participant DB as Database
    participant Worker as Background Worker

    UI->>API: POST /approvals/{id}/approve
    API->>DB: Mark approval request decided
    API->>Worker: resume_workflow_background(run_id, ticket_id, "approve")
    Worker->>DB: Load checkpointer state
    Worker->>Worker: graph.ainvoke(Command(resume="approve"))
    Worker->>DB: Save final state, mark run completed
    API->>UI: 200 {"detail": "approved"}
```

*P11-2: the approval API marks the request decided and triggers a background worker to resume the graph.*

**Design rule:** `resume_workflow_background` runs on a threadpool (same pattern as `run_workflow_background`). It never raises — errors are logged and the run is marked `error`. The API returns immediately; the UI polls `GET /tickets/{id}/workflow` to see the updated status.

---

## P11-3 · Escalation routing

**What changed:** No infra change — the escalation node writes to the database (escalations row, ticket status update) but doesn't pause or resume. It's a synchronous write inside the graph.

---

## Final architecture (end of Phase 11)

```mermaid
graph TB
    subgraph Frontend
        UI[Next.js Support Console]
    end
    subgraph Backend
        API[FastAPI API Server]
        WFS[Workflow Service]
        AS[Approval Service]
        Graph[LangGraph Graph]
    end
    subgraph Storage
        DB[(PostgreSQL / SQLite)]
        CP[(Checkpointer Store)]
        Redis[(Redis / fakeredis)]
    end
    subgraph Worker Threads
        BG1[Background Worker - Run]
        BG2[Background Worker - Resume]
    end

    UI -->|POST /tickets/{id}/run| API
    API -->|202 queued| UI
    API --> BG1
    BG1 --> Graph
    Graph -->|save state| CP
    Graph -->|write events| DB
    Graph -->|pause at interrupt| BG1
    BG1 -->|wait| WFS

    UI -->|POST /approvals/{id}/approve| API
    API --> AS
    AS -->|mark decided| DB
    AS --> BG2
    BG2 -->|load state| CP
    BG2 -->|resume graph| Graph
    Graph -->|save final state| DB
    BG2 -->|completed| WFS

    WFS -->|poll| UI
```

*Final architecture: the UI triggers a run (background worker), the graph pauses at `interrupt()` (checkpointer stores state), the UI triggers approval (background worker resumes the graph from the checkpointer).*

---

## Networking and routing

### Demo mode (local development)

- **FastAPI** listens on `localhost:8000`.
- **Next.js** (Phase 12) listens on `localhost:3000` and proxies `/api/*` to `localhost:8000`.
- **SQLite** stores tickets, runs, events, escalations, approvals, customer memory.
- **Checkpointer** stores graph state in a separate SQLite file (`data/checkpoints.db`).
- **fakeredis** stores short-term memory (in-process, no network).

### Cloud mode (Postgres + Redis)

- **FastAPI** runs in a container (Docker) on port 8000.
- **PostgreSQL** (RDS / Cloud SQL / Azure Database) stores all tables.
- **Checkpointer** uses a Postgres table (same connection, different table).
- **Redis** (ElastiCache / Memorystore / Azure Cache) stores short-term memory.
- **Load balancer** routes traffic to multiple FastAPI instances (all stateless; the checkpointer is the shared state).

### Approval flow in cloud

1. Support agent clicks "Approve" in the Next.js UI.
2. Next.js sends `POST /api/v1/approvals/{id}/approve` to the load balancer.
3. The load balancer routes to a FastAPI instance.
4. FastAPI marks the approval request decided in Postgres.
5. FastAPI triggers `resume_workflow_background` on a threadpool.
6. The worker loads the checkpointer state from Postgres, resumes the graph, writes the final state, marks the run completed.
7. The UI polls `GET /api/v1/tickets/{id}/workflow` every 2 seconds and sees the updated status.

---

## Summary of infra evolution

| Subtask | What changed | Why |
|---------|-------------|-----|
| P11-1 | Added checkpointer store (SQLite file or Postgres table) | Store graph state when `interrupt()` fires, restore it on resume |
| P11-2 | Added `POST /approvals/{id}/approve` and `POST /approvals/{id}/reject` APIs + background worker | Accept the human decision and resume the paused graph |
| P11-3 | No infra change (escalation is a synchronous DB write) | Escalation doesn't pause — it hands off and ends |
| P11-4 | No infra change (the `_approved` flag is a state field) | The flag travels inside the graph state |
| P11-5 | No infra change (demo script is a client) | The script calls the existing APIs |

**The system now supports long-running workflows that pause for minutes or hours, resume when a human decides, and stay durable across restarts.**