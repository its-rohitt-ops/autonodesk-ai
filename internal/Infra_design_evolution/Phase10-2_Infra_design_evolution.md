# Phase 10-2: Infrastructure Design Evolution — Node Wiring and Component Routing

## Introduction

Phase 10-2 built the first three **active nodes** of the LangGraph workflow. This
document explains how those nodes connect to the existing infrastructure: how data flows
from the API layer through the state and checkpointer into the node functions, how the
nodes reach the database, and where the tracing seam sits in the component wiring.

---

## Component Wiring Overview

```mermaid
flowchart LR
    subgraph "API Layer"
        API["api/tickets.py<br/>POST /tickets/{id}/run"]
        WS["workflow_service<br/>start_workflow(state)"]
    end
    
    subgraph "Graph Layer (Phase 10-1 + 10-2)"
        G["LangGraph<br/>astream"]
        C["Checkpointer<br/>(SQLite/Postgres<br/>thread store)"]
        SN["Supervisor Nodes<br/>understand_ticket<br/>classify_severity<br/>ticket_summary"]
    end
    
    subgraph "Agent Layer"
        SPA["SupportSupervisorAgent<br/>(specialist class)"]
    end
    
    subgraph "Data Layer"
        DB["SQLite / Postgres<br/>tickets table"]
        REPO["TicketRepository<br/>(SQLAlchemy)"]
    end
    
    subgraph "Tracing Seam"
        TR["NullTracer<br/>(inactive)"]
    end
    
    API --> WS --> G
    G --> SN
    SN --> SPA
    SN --> TR
    SPA --> DB
    SPA --> REPO
    SN -. "ticket_summary" .-> REPO
    REPO -.-> DB
    C -.-> DB
```

---

## Node-to-Infrastructure Wiring Detail

### How a Node Calls the Specialist Agent

Each node imports its specialist agent from `agents/specialists/` and calls it directly.
There is no message queue or RPC between them — they run in the same Python process.

```python
# agents/nodes/supervisor.py
from agents.specialists.supervisor import SupportSupervisorAgent

async def understand_ticket(state: SupportState) -> dict:
    classification = await SupportSupervisorAgent().understand_ticket(text)
    # ...
```

```mermaid
sequenceDiagram
    participant LangGraph as LangGraph Runtime
    participant Node as supervisor.py<br/>understand_ticket()
    participant Agent as SupportSupervisorAgent
    participant Guardrail as guardrails.py<br/>scan_for_injection()
    participant DB as Database
    
    LangGraph->>Node: Call node with state
    Node->>Guardrail: scan_for_injection(ticket_text)
    Guardrail-->>Node: InjectionScan(flagged, patterns)
    
    Node->>Agent: SupportSupervisorAgent().understand_ticket(text)
    Agent-->>Node: Classification(category, summary)
    
    Node->>Node: Compose partial dict
    Node->>Tracer: NullTracer.record_llm(...)
    Tracer-->>Node: (no-op)
    
    Node-->>LangGraph: {"classification": ..., "injection_flagged": True, ...}
```

### How ticket_summary Writes to the Database

The summary node is the only supervisor node that touches the database directly. It uses
the same `get_sync_engine()` that the rest of the backend uses, but the import happens
differently:

```mermaid
flowchart TB
    subgraph "DB Connection Wiring"
        direction LR
        Import["supervisor.py<br/>imports get_sync_engine<br/>at module level"]
        
        subgraph "At start-up"
            Core["backend/app/core/database.py<br/>get_sync_engine()"]
            Engine["Returns a sync Engine<br/>configured from DATABASE_URL"]
        end
        
        subgraph "In the node"
            Session["Session(get_sync_engine())"]
            Repo["TicketRepository.update(...)"]
            Commit["session.commit()"]
        end
        
        Import --> Core
        Core --> Engine
        Session --> Engine
        Session --> Repo --> Commit
    end
```

### The Monkeypatch Challenge (and How We Solved It)

When the test `db` fixture patches `get_sync_engine`, Python's module-level import means
the node has a *copy* of the original function reference, not a reference to the
module-level lookup. Patching `database_module.get_sync_engine` leaves the node's copy
untouched.

```python
# In supervisor.py (at import time):
from backend.app.core.database import get_sync_engine  # binds a local reference

# In the test fixture:
monkeypatch.setattr(database_module, "get_sync_engine", lambda: engine)  # patches the module
# supervisor's get_sync_engine is still the original!

# Fix: also patch the supervisor module's reference:
monkeypatch.setattr(supervisor_module, "get_sync_engine", lambda: engine)
```

```mermaid
flowchart LR
    subgraph "Before monkeypatch"
        M1["database_module.get_sync_engine<br/>(module function)"]
        N1["supervisor.get_sync_engine<br/>(import-time reference)"]
    end
    
    subgraph "After patching only the module"
        M2["database_module.get_sync_engine<br/>PATCHED → test engine"]
        N2["supervisor.get_sync_engine<br/>STILL original function"]
    end
    
    subgraph "After patching both namespaces"
        M3["database_module.get_sync_engine<br/>PATCHED → test engine"]
        N3["supervisor.get_sync_engine<br/>PATCHED → test engine"]
    end
```

---

## Docker / Container Wiring (Same as Phase 10-1)

Phase 10-2 does not change the Docker topology. The nodes run in the same Python process
as the FastAPI application, which is containerised as a single service:

```mermaid
flowchart LR
    subgraph "Docker Network: autonodesk"
        Traefik["Traefik<br/>(reverse proxy)"]
        Web["Next.js<br/>port 3000"]
        API["FastAPI<br/>port 8000"]
        PG[("PostgreSQL<br/>port 5432")]
        Redis[("Redis<br/>port 6379")]
        Qdrant[("Qdrant<br/>port 6333<br/>not used yet)"]
    end
    
    Browser --> Traefik
    Traefik --> Web
    Traefik --> API
    
    API --> PG
    API --> Redis
    API --- Qdrant
    
    subgraph "Inside FastAPI container"
        FastAPI_App["main.py"]
        LangGraph["LangGraph<br/>(in-process)"]
        Nodes["Supervisor Nodes<br/>(understand, classify,<br/>summarise)"]
        Agents["Specialist Agents<br/>(SupportSupervisorAgent)"]
        
        FastAPI_App --> LangGraph
        LangGraph --> Nodes
        Nodes --> Agents
    end
```

---

## Routing: How a Run Request Reaches the Nodes

The full HTTP-to-node request path:

```mermaid
sequenceDiagram
    participant Client as Browser / API client
    participant FastAPI as FastAPI (main.py)
    participant Router as api/tickets.py
    participant WS as workflow_service
    participant Graph as LangGraph
    participant N1 as understand_ticket
    participant N2 as classify_severity
    participant N3 as ticket_summary
    participant DB as Database
    
    Client->>FastAPI: POST /api/v1/tickets/CD-1001/run
    
    FastAPI->>Router: Called by route handler
    Router->>WS: create_run(ticket_id)
    WS-->>Router: 202 Accepted (workflow_id)
    
    Router->>WS: BackgroundTasks: start_workflow(state)
    
    WS->>Graph: astream(state, config)
    
    Graph->>N1: Call node 1
    N1->>N1: Read ticket text + classify
    N1-->>Graph: Partial dict (classification...)
    
    Graph->>N2: Call node 2 with state + N1's partial
    N2->>N2: Assess severity
    N2-->>Graph: Partial dict (severity...)
    
    Graph->>N3: Call node 3
    N3->>DB: Write summary + category + severity
    DB-->>N3: OK
    N3-->>Graph: Partial dict (summary...)
    
    Graph-->>WS: Final state (union of all partials)
```

---

## Key Wiring Decisions

| Decision | Why |
|----------|-----|
| In-process LangGraph (no separate worker) | Simpler deployment; the graph is not a separate service but a library call from the API process |
| Sync SQLAlchemy for the summary write | The node runs inside an async context, but SQLite requires synchronous SQLAlchemy for proper transaction isolation |
| `StaticPool` in tests | Each test gets its own database file; `StaticPool` makes every session in the test share one connection, so committed rows are visible across sessions |
| Multiple monkeypatch targets for DB | Python's import-time binding means the node's `get_sync_engine` reference must be patched in the node module, not just the source module |

---

## What Phase 10-2 Adds to the Infrastructure

| Component | Before P10-2 | After P10-2 |
|-----------|-------------|-------------|
| `agents/nodes/supervisor.py` | Did not exist | 353 lines — 3 active nodes |
| `agents/nodes/__init__.py` | 1-line stub | 93 lines — node registry + route order |
| `agents/nodes/tracing.py` | Did not exist | 158 lines — tracing seam (inactive) |
| Mid-run DB writes | None | `ticket_summary` writes to `tickets` table |
| Integration tests | 789 | 829 (31 new) |

---

## Next Steps for Infrastructure

Phase 10-3 will add the investigation nodes (customer context, knowledge, trouble-
shooting). These reuse the same wiring pattern but add:
- Reads from the `customers` and `subscriptions` tables
- The RAG pipeline for knowledge retrieval (vector store, hybrid search)
- The `Qdrant` database connection (Docker wiring)

Phase 10-6 will activate the tracing seam and add the `workflow_events` table writes.