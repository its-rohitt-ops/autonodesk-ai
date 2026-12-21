# Phase 6 — Infrastructure Design Evolution

*How the Phase 6 tool layer and integrations are wired, routed, and eventually containerised — component by component, with mermaid diagrams, from "two modules in one process" to the deployed stack.*

> Phase 6's infrastructure story: the tool registry adds **no new process, no new port, and no new dependency** — it is a routing layer *inside* the existing backend process. The integrations layer is where infrastructure would live in production, and Phase 6 deliberately builds the *shape* of that infrastructure while keeping the wires unplugged (mocks).

---

## Starting point — infrastructure after Phase 5

```mermaid
graph TB
    subgraph Host["Developer machine / single container"]
        BE["FastAPI :8000<br/>backend/app · rag/"]
        DB[(SQLite ./data/support.db<br/>or Postgres)]
        RD[(fakeredis in-process<br/>or Redis :6379)]
        VS[(vector store<br/>in-memory)]
    end
    FE[Next.js :3000] -->|HTTP| BE
    BE --> DB
    BE --> RD
    BE --> VS
    subgraph NotYet["Not built"]
        TR[Tool registry]
        EXT[External services<br/>email · chat · billing]
    end
    style TR stroke-dasharray: 5 5
    style EXT stroke-dasharray: 5 5
```

Ports in play: **:3000** frontend, **:8000** backend, **:6379** Redis, **:6333** Qdrant (cloud only). Phase 6 adds **zero new ports** — in demo mode and in cloud mode alike.

---

## P6-1 — The registry: a routing layer inside one process

The registry's "infrastructure" is import-time wiring plus one lazily-built singleton. No service, no thread, no queue:

```mermaid
graph LR
    subgraph Proc["One Python process (the backend)"]
        CALLER[Caller code] -->|"get_tool_registry()"| REG[_registry singleton]
        REG -->|"first build only"| IMP["import support_tools, write_tools<br/>(registration side effect)"]
        IMP --> REG
        REG -->|execute| FN["tool function<br/>asyncio.wait_for(fn, TOOL_TIMEOUT_SECONDS)"]
    end
    style REG fill:#e8f5e9
```

Wiring details:

| Concern | P6-1 answer |
|---|---|
| Singleton lifecycle | `get_tool_registry()` builds once per process; `reset_tool_registry()` lets tests rebuild in isolation |
| Registration | By import side effect — each tool module calls `registry.register(...)` at module level; no plugin config, no entry points |
| Timeout mechanism | `asyncio.wait_for` around every call; `TOOL_TIMEOUT_SECONDS` read from `Settings` (default 30 s) |
| Error routing | Every exception → `ToolResult(ok=False, error=...)`; the exception never crosses the registry boundary |
| Config surface | No new env var beyond `TOOL_TIMEOUT_SECONDS` (already mirrored in `.env.example` conventions) |

Why this matters for infrastructure: because the guard is **in-process routing**, there is nothing to deploy, nothing to health-check, and nothing to get wrong between environments. The safety guarantee is identical on a laptop and in a container — it is a property of the code path, not of the topology.

---

## P6-2 — Read tools: existing wiring, new names

The five read tools introduce no new connections. Each tool opens a short-lived database session through the **existing** engine factory — the same one the API layer uses:

```mermaid
graph TB
    subgraph BE["FastAPI :8000 (unchanged topology)"]
        RT[support_tools × 5] -->|"Session(get_sync_engine())<br/>per call, closed after"| ENG[(sync engine)]
        T4[search_docs] --> KS[knowledge_service<br/>in-process, uses vector store]
    end
    ENG --> DB[(support DB)]
    KS --> VS[(vector store)]
    style RT fill:#e8f5e9
```

| Concern | P6-2 answer |
|---|---|
| DB connections | No pool changes: tools reuse `get_sync_engine()` — same pool, same settings, same health checks as HTTP traffic |
| Session lifetime | One session per tool call, closed immediately — no connection can leak across workflow steps |
| Knowledge access | `search_docs` calls `knowledge_service` in-process; no HTTP hop, no second copy of the pipeline |
| Demo-mode guarantee | Everything above works with SQLite + in-memory vector store: zero external services |

The infra rule enforced here (CLAUDE.md §4.2): tools use repositories, never raw SQL, and never talk HTTP to their own backend. A tool call is a function call, not a network event — which is why tool latency is microseconds, not milliseconds.

---

## P6-3 — Write tools: the approval side of the wire

Write tools add no infrastructure either — but they change *what flows through existing infrastructure*: the approval-gated tools route their output into tables that Phase 11's API will expose.

```mermaid
graph TB
    subgraph BE["FastAPI :8000"]
        WT[write_tools × 4] -->|"Session(get_sync_engine())"| ENG[(sync engine)]
    end
    ENG --> T1[(tickets · escalations)]
    ENG --> T2[(workspaces)]
    ENG --> T3[(resolution_actions<br/>status=pending_approval)]
    FUTURE[Phase 11 approval API<br/>+ UI button] -.reads later.-> T3
    style T3 fill:#fff3e0
    style FUTURE stroke-dasharray: 5 5
```

Design facts with infra consequences:

- **The refund is a row, not a network call.** `create_refund_request` writes `resolution_actions`; no billing service is contacted at tool time. The "execute after approval" path (Phase 11) is where a billing integration would finally be dialled.
- **Auditability comes free.** Rows written by tools sit in the same database the Phase 3 audit middleware and the events API already read — a reviewer can see every proposed action with its timestamp.
- **No queue, no scheduler.** The pending row *is* the durable state; the LangGraph checkpointer (Phase 10) holds the paused workflow. If the process restarts, both survive.

---

## P6-4 — Integrations: the wires that are deliberately unplugged

This is the only sub-task with a production-shaped topology — and the reason Phase 6 can show the deployed diagram while shipping mocks:

```mermaid
graph TB
    subgraph BE["FastAPI :8000"]
        FAC[integrations/factory.py]
        MOCK[mock/services.py × 4<br/>in-memory, record calls]
    end
    subgraph Prod["Real deployment (Phase 14+)"]
        EM[Email provider API]
        CH[Chat provider API]
        BL[Billing API]
        WA[Workspace admin API]
    end
    CALLER[Callers] -->|get_billing_service()| FAC
    FAC -->|today: always| MOCK
    FAC -.->|when enabled:<br/>one function body changes| Prod
    style MOCK fill:#e8f5e9
    style Prod stroke-dasharray: 5 5
```

| Concern | P6-4 answer |
|---|---|
| Network egress | None. Mocks keep the process fully offline — satisfying F14 with zero config |
| Secrets | None needed. No API keys exist to leak; `.env` gains nothing in Phase 6 |
| Swap mechanism | `factory.py` getters; a real adapter is a class satisfying the `@runtime_checkable` Protocol |
| Test strategy | Mocks record every call (`sent`, `requests` lists) — assertions without a server |
| Deployment impact | Zero new containers. The compose stack of Phase 14 is unchanged by integrations |

The egress point to state in a design review: **a system that cannot reach the network cannot leak to it.** Demo mode's isolation is structural, not firewall-dependent.

---

## End-of-phase deployment view (docker compose, Phase 6 components)

Phase 6 adds nothing to the container topology — the tools and mocks live inside the backend container:

```mermaid
graph TB
    subgraph Compose["docker compose network: clouddesk"]
        FE["frontend :3000"]
        BE["backend :8000<br/>backend/app/tools + integrations<br/>inside this image"]
        RD[(redis :6379)]
        PG[(postgres :5432)]
        Q[(qdrant :6333<br/>cloud only)]
    end
    FE -->|/api/v1| BE
    BE --> RD
    BE --> PG
    BE -.->|memory mode: none<br/>qdrant mode: http| Q
    EXT[External email / chat / billing]
    BE x--x|"no connection — mocks<br/>until Phase 14"| EXT
    style EXT stroke-dasharray: 5 5
```

| Component | Demo mode | Cloud mode | New port? | New container? |
|---|---|---|---|---|
| Tool registry + policy | inside backend process | inside backend process | no | no |
| Read/write tools | inside backend process | inside backend process | no | no |
| Integrations | in-memory mocks | real adapters (Phase 14+) | no | no |
| Approval state | rows in support DB | rows in Postgres | no | no |

The design goal achieved: **the entire governed-action layer adds zero containers, zero ports, and zero outbound connections** — while the deployed shape of its future is already drawn.

---

## Infra evolution summary

| Stage | New infra | Wiring mechanism | Failure routing |
|---|---|---|---|
| P6-1 | none | lazy singleton + import-time registration; `asyncio.wait_for` timeouts | exceptions → `ok=False`; timeout cancels the call |
| P6-2 | none | `Session(get_sync_engine())` per call over the existing pool | tool raises → registry converts; DB health stays the API's concern |
| P6-3 | none | writes to existing tables (`resolution_actions` pending rows) | refused-before-write leaves zero rows; state survives restarts |
| P6-4 | none (mocks) | factory getters return in-process mocks; Protocol as the seam | no network → no network failures; call records are the test oracle |