# Phase 10-3: Infrastructure Design Evolution — Investigate Node Wiring

## Introduction

Phase 10-3 built the three **investigate nodes** of the LangGraph workflow:
`customer_context`, `knowledge_retrieval` and `troubleshooting`, all in
`agents/nodes/investigate.py`. This document explains how those nodes wire into
the infrastructure built in earlier phases: the tool registry, the database, the
LLM provider, and the (still inactive) tracing seam. It follows the same wiring
pattern as the supervisor nodes of Phase 10-2 — read state, call the
specialist, trace, return a partial dict — but adds two new infrastructure
touches: **read-only tool execution through the policy-checked registry** and
the first **LLM call from an investigate node** (guarded by `call_structured`).

---

## Component Wiring Overview

```mermaid
flowchart LR
    subgraph "API Layer"
        API["api/tickets.py<br/>POST /tickets/{id}/run"]
        WS["workflow_service<br/>start_workflow(state)"]
    end

    subgraph "Graph Layer (Phase 10-1 + 10-2 + 10-3)"
        G["LangGraph<br/>astream"]
        C["Checkpointer<br/>(SQLite/Postgres<br/>thread store)"]
        SN["Supervisor Nodes<br/>understand_ticket<br/>classify_severity"]
        IN["Investigate Nodes (P10-3)<br/>customer_context<br/>knowledge_retrieval<br/>troubleshooting"]
    end

    subgraph "Agent Layer (Phase 9)"
        CA["CustomerAgent<br/>(agents/specialists/customer.py)"]
        KA["KnowledgeAgent<br/>(agents/specialists/knowledge.py)"]
        TA["TroubleshootingAgent<br/>(agents/specialists/troubleshooting.py)"]
    end

    subgraph "Tool Layer (Phase 6)"
        REG["ToolRegistry<br/>get_tool_registry()"]
        POL["ToolPolicy<br/>(read-only = no approval)"]
    end

    subgraph "Data Layer"
        DB[("SQLite / Postgres<br/>customers, subscriptions,<br/>tickets, incidents,<br/>support_articles,<br/>customer_memory")]
        REPO["CustomerRepository<br/>SubscriptionRepository<br/>TicketRepository<br/>IncidentRepository"]
        KS["knowledge_service<br/>search_knowledge()<br/>(hybrid retriever + cache)"]
        FILE["sample_data/<br/>previous_resolutions.json"]
    end

    subgraph "LLM Seam"
        LLM["call_structured()<br/>backend/app/core/llm.py<br/>(guarded, fake in DEMO mode)"]
    end

    subgraph "Tracing Seam"
        TR["NullTracer<br/>(inactive until P10-6)"]
    end

    API --> WS --> G
    G --> SN
    G --> IN
    IN --> CA --> REG
    IN --> KA --> REG
    IN --> TA --> LLM
    REG --> POL
    REG --> REPO --> DB
    REG --> KS
    KA --> FILE
    CA -.-> DB
    SN -.-> DB
    IN --> TR
    C -.-> DB
```

Two of the three nodes reach infrastructure **only through the tool registry**
(`CustomerAgent`, `KnowledgeAgent`); the third (`TroubleshootingAgent`) reaches
it through the **LLM seam** only. The one exception: the Customer Agent's memory
notes section opens a database session directly (details below).

---

## Node-to-Infrastructure Wiring Detail

### `customer_context` — tool registry + one direct DB session

The node reads `customer_id` from the state and delegates everything to
`CustomerAgent().run(customer_id)`. The agent makes **four registry calls**
(`get_customer`, `get_subscription`, `get_ticket_history`,
`check_service_status`) plus one direct database access for long-term memory.

```mermaid
sequenceDiagram
    participant Graph as LangGraph Runtime
    participant Node as investigate.py<br/>customer_context()
    participant Agent as CustomerAgent
    participant Reg as ToolRegistry<br/>(get_tool_registry())
    participant Tools as support_tools.py
    participant DB as Database
    participant Mem as LongTermMemory<br/>(get_sync_engine)
    participant Tracer as NullTracer

    Graph->>Node: state (customer_id)
    Node->>Agent: run(customer_id)
    Agent->>Reg: execute("get_customer", {...})
    Reg->>Tools: policy check (read-only, no approval) → call
    Tools->>DB: Session(get_sync_engine()) → CustomerRepository.get()
    DB-->>Tools: customer row (or LookupError → ok=False)
    Tools-->>Agent: ToolResult(ok, data)
    Agent->>Reg: execute("get_subscription", ...)
    Agent->>Reg: execute("get_ticket_history", ...)
    Agent->>Reg: execute("check_service_status", {})
    Agent->>Mem: Session(get_sync_engine()) → LongTermMemory.recall(customer_id)
    Note over Agent,Mem: try/except — a memory failure returns [] and never breaks the run
    Agent-->>Node: CustomerContext (found=True/False)
    Node->>Tracer: record_llm(tracer, node, usage, ms, "customer_context")
    Node-->>Graph: {"customer_context": ..., "token_usage": {}, "completed_nodes": [...]}
```

**Why the direct DB session?** Memory is an *enhancement*, not a tool
(CLAUDE.md §7.5). `LongTermMemory.recall` lives in `memory/long_term.py` and
takes a SQLAlchemy session; the agent opens it with the same
`Session(get_sync_engine())` pattern the API layer and the tools use
(`agents/specialists/customer.py`, `_memory_notes`). The call sits inside a
broad `except Exception` (`# noqa: BLE001`) so a database failure degrades the
notes section to `[]` — it never fails the node.

### `knowledge_retrieval` — tool registry + one JSON file

The node reads the ticket text (via the shared `ticket_text` helper imported
from `agents.nodes.supervisor`) and the `classification` the earlier nodes
committed, then delegates to `KnowledgeAgent().run(...)`.

```mermaid
sequenceDiagram
    participant Graph as LangGraph Runtime
    participant Node as investigate.py<br/>knowledge_retrieval()
    participant Agent as KnowledgeAgent
    participant Reg as ToolRegistry
    participant KS as knowledge_service<br/>search_knowledge()
    participant File as previous_resolutions.json
    participant Tracer as NullTracer

    Graph->>Node: state (subject, body, classification)
    Node->>Agent: run(ticket_text, subject=..., category=...)
    Agent->>Reg: execute("search_docs", {query, top_k=5})
    Reg->>KS: search_knowledge() (hybrid retriever + short-term cache)
    KS-->>Reg: [{id, title, source, snippet, score}, ...]
    Reg-->>Agent: ToolResult(ok, data)
    Agent->>File: read + Jaccard overlap → similar cases (F6)
    Note over Agent,File: Deterministic only — no LLM, no database
    Agent-->>Node: KnowledgeFindings(evidence, similar_cases, mode)
    Node->>Tracer: record_llm(..., "knowledge")
    Node-->>Graph: {"knowledge": ..., "token_usage": {}, ...}
```

No database session and no LLM call happen in this node. The database is
touched only *indirectly*: `search_docs` runs the hybrid retriever inside
`knowledge_service`, which serves from the indexed knowledge store and the
`support_articles` table content, behind the short-term retrieval cache
(`rag:{mode}:{category}:{top_k}:{query}`, 300-second TTL). The similar-case
matching reads `sample_data/previous_resolutions.json` fresh each call — the
file is small demo data and re-reading keeps tests that write their own case
file correct without cache invalidation.

### `troubleshooting` — one guarded LLM call

The last node of the stage. It reads `customer_context` and `knowledge` from
the state (both optional) and delegates to `TroubleshootingAgent().run(...)`,
which makes exactly **one** `call_structured` call.

```mermaid
sequenceDiagram
    participant Graph as LangGraph Runtime
    participant Node as investigate.py<br/>troubleshooting()
    participant Agent as TroubleshootingAgent
    participant LLM as call_structured()<br/>backend/app/core/llm.py
    participant Tracer as NullTracer

    Graph->>Node: state (subject, body, classification, context, findings)
    Note over Node: category falls back to Category.OTHER<br/>when classification is absent
    Node->>Agent: run(subject, body, category, context, findings)
    Agent->>Agent: wrap_untrusted(body) — N4 prompt-injection boundary
    Agent->>LLM: call_structured(Diagnosis, task="diagnose", prompt, fallback)
    alt provider available
        LLM-->>Agent: Diagnosis (model answer)
    else provider outage / bad payload
        LLM-->>Agent: fallback Diagnosis (playbook-only, F14)
    end
    Agent->>Agent: append category playbook steps (de-duplicated)
    Agent-->>Node: Diagnosis(probable_causes, steps)
    Node->>Tracer: record_llm(..., "diagnosis")
    Node-->>Graph: {"diagnosis": ..., "token_usage": {}, ...}
```

The node never fails on a provider outage: `call_structured` returns the
deterministic fallback — the category playbook diagnosis — on any provider
failure, and the specialist then *adds* the playbook steps regardless, so a
model miss cannot leave the run empty. The ticket body is untrusted text (N4)
and is wrapped with `wrap_untrusted` before it reaches the prompt.

### The Tracing Seam (NullTracer — inactive until P10-6)

All three nodes call `tracer_for(state)` and then `record_llm(tracer, node,
usage, duration_ms, label)` from `agents/nodes/tracing.py`. In P10-3 no tracer
is injected into the state, so `tracer_for` returns the `NullTracer` and every
record is a no-op. `record_llm` also wraps the tracer call in
`try/except Exception` (`# noqa: BLE001`), so even when P10-6 activates a real
tracer, a tracing failure is logged as data and can never fail a run.

The `record_tool_calls` seam already exists in `tracing.py` (it accepts both
`ToolResult`-shaped objects and plain dicts) and is wired for the resolve
stage; the investigate nodes trace the *aggregate* LLM record per node rather
than each individual tool call, keeping the checkpointed payload small.

---

## Data Layer Connections

| Table | Reached via | Used by |
|-------|-------------|---------|
| `customers` | `get_customer` tool → `CustomerRepository.get()` | `customer_context` |
| `subscriptions` | `get_subscription` tool → `SubscriptionRepository.get_by_customer()` | `customer_context` |
| `tickets` | `get_ticket_history` tool → `TicketRepository.list_by_customer()` | `customer_context` |
| `incidents` | `check_service_status` tool → `IncidentRepository.get_current()` | `customer_context` |
| `customer_memory` | `LongTermMemory.recall()` on a direct `Session(get_sync_engine())` | `customer_context` (notes section) |
| `support_articles` | `search_docs` tool → `knowledge_service.search_knowledge()` (hybrid retriever over the index) | `knowledge_retrieval` |
| `previous_resolutions.json` (file, not a table) | `KnowledgeAgent._load_cases()` | `knowledge_retrieval` |

Rules that keep this table honest:

- **Agents never write SQL directly** (CLAUDE.md §4.2). Every table access
  goes through a registered tool, with the single documented exception of the
  memory-notes recall, which goes through the `LongTermMemory` facade, not SQL.
- **Every tool opens its own sync session** — `Session(get_sync_engine())`,
  the same pattern as the API layer — so tool sessions are independent of each
  other and of the checkpointer connection.
- **Checkpoints and data stay separate.** The nodes write typed slices
  (`customer_context`, `knowledge`, `diagnosis`) to the graph state; the
  checkpointer persists those slices, and the `knowledge` slice is *replaced
  in place* precisely so the retrieved articles are not re-written to the
  checkpoint after every later node (CLAUDE.md §7.3).

---

## Tool Policy and Approval Gates

The investigate nodes touch only tools listed in `READ_ONLY_TOOLS`
(`backend/app/tools/policy.py`): `get_customer`, `get_subscription`,
`get_ticket_history`, `search_docs`, `check_service_status`. The policy layer
classifies all of them as `requires_approval=False, writes=False`, so the
registry executes them without a human gate.

```mermaid
flowchart LR
    Call["Specialist calls<br/>registry.execute(name, args)"] --> Known{"Tool registered?"}
    Known -- no --> Deny["ok=False:<br/>'unknown tools require approval'"]
    Known -- yes --> Policy{"ToolPolicy.describe()<br/>requires_approval?"}
    Policy -- "yes (reset_demo_setting,<br/>create_refund_request)" --> Gate["ok=False:<br/>'requires human approval'"]
    Policy -- "no (READ_ONLY_TOOLS)" --> Run["Execute tool fn<br/>→ ToolResult"]
```

Two consequences for the investigate stage:

1. **No approval gate can ever stall the run.** The nodes only execute
   read-only tools, and unknown tools are the safest case: not registered →
   approval required → `ok=False`, which the specialists treat as a degraded
   section, not an exception.
2. **The nodes never call the approval-required tools.** Refunds and demo
   resets belong to the resolve stage (P10-4 / Phase 11), not the investigation.

---

## Error Isolation: Every Section Degrades Independently

The specialists were built (Phase 9) to degrade internally, so the nodes mostly
cannot fail except on an unexpected exception. The degradation map:

```mermaid
flowchart TB
    subgraph "customer_context"
        C1["customer not found<br/>→ found=False, empty sections"]
        C2["subscription tool fails<br/>→ subscription=None"]
        C3["ticket history fails<br/>→ prior_tickets=[]"]
        C4["memory recall raises<br/>→ notes=[] (noqa: BLE001)"]
        C5["service status fails<br/>→ incidents=[]"]
    end
    subgraph "knowledge_retrieval"
        K1["search_docs fails / blank query<br/>→ evidence=[]"]
        K2["case file missing<br/>→ similar_cases=[]"]
    end
    subgraph "troubleshooting"
        T1["provider outage<br/>→ call_structured returns<br/>fallback Diagnosis"]
        T2["classification absent<br/>→ Category.OTHER playbook"]
        T3["context/findings absent<br/>→ diagnose without them"]
    end
```

Design rule: **degradation is data, not a crash.** A degraded
`CustomerContext(found=False)`, `KnowledgeFindings(evidence=[])` or
playbook-only `Diagnosis` is stored in the slice as-is and the route continues.
Each node returns the same two reducer keys every completed node must claim:
`completed_nodes: [node_id]` and `current_node` — the frontend's progress
rendering depends on them.

---

## Scaling Considerations

If a node needed to scale horizontally (more runs per second), what would
change:

| Component | Today | At scale |
|-----------|-------|----------|
| Tool sessions | Each tool opens its own `Session(get_sync_engine())` per call | Connection pooling (already SQLAlchemy's default); read replicas for `get_ticket_history` |
| Knowledge retrieval | Hybrid retriever + 300 s short-term cache in-process | Vector store (Qdrant, already in Docker wiring but unused) + a shared cache (Redis) instead of the in-process one |
| `previous_resolutions.json` | Re-read from disk every call | Index the corpus into a table or vector store once |
| LLM call | One guarded `call_structured` per run, fake provider in DEMO mode | Provider rate-limit handling stays inside `call_structured`; the fallback keeps runs completing under outage |
| Node execution | In-process LangGraph inside the FastAPI worker | Move the graph to a worker queue (the state/checkpointer contract already survives this — nodes are pure functions of state) |
| Tracing | NullTracer | P10-6 activates the seam; a real tracer is an async sink and cannot block a run |

The key property that makes horizontal scaling tractable: **the nodes are
stateless.** Every specialist takes its inputs (registry, cases path, provider)
via constructor injection or the shared registry, so any worker can run any
node as long as it can reach the same database, tool registry and (optionally)
LLM provider.

---

## Key Wiring Decisions

| Decision | Why |
|----------|-----|
| Tools as the only data path | CLAUDE.md §4.2 — one audited, policy-checked surface instead of scattered SQL |
| Memory recall as a direct session | Memory is an enhancement (§7.5); the `LongTermMemory` facade is not a tool, and its failure must never break the run |
| `knowledge` as a replaced slice, not a reducer field | The largest payload in the run; a reducer would re-write the articles to the checkpoint after every later node |
| One guarded LLM call in `troubleshooting` | `call_structured` returns the playbook fallback on any provider failure (F14); the node cannot raise on an outage |
| `_usage_of` on every result | Specialists expose no `token_usage`/`calls` attribute, so usage reads `{}` — the cost metrics stay honest rather than guessing at a price |
| `wrap_untrusted` on the ticket body | N4 — the body is untrusted text and is boundary-wrapped before it reaches the prompt |

---

## What Phase 10-3 Adds to the Infrastructure

| Component | Before P10-3 | After P10-3 |
|-----------|-------------|-------------|
| `agents/nodes/investigate.py` | Did not exist | 226 lines — 3 active nodes |
| `agents/nodes/__init__.py` | 3 supervisor nodes in `GRAPH_NODES` | 5 node ids — investigate stops added in route order |
| Registry calls from the graph | None (tools existed, unwired) | 4 read-only tools executed per investigation run |
| Direct DB access from a node | None | Memory-notes recall via `LongTermMemory` (degrades to `[]`) |
| LLM calls from a node | None (supervisor nodes are rule-based) | One guarded `call_structured` in `troubleshooting` |
| Typed slices in state | `classification`, `severity`, ... | `customer_context`, `knowledge`, `diagnosis` |

---

## Next Steps for Infrastructure

Phase 10-4 will add the resolve nodes (`resolution_planning`, `risk_check`,
`execute_resolution`). These are the first nodes that may call the
**approval-gated** tools (`create_refund_request`), so the tool policy's
approval path and the `approval_requests` table become live infrastructure.

Phase 10-6 will activate the tracing seam (replace `NullTracer` with a real
tracer) and add the `workflow_events` table writes. The `record_tool_calls`
seam is already in `tracing.py`, shaped to accept both tool results and plain
dicts, so activation does not touch the node code.