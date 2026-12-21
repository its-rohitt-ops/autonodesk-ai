# Phase 8 — Infrastructure Design Evolution

*How the Phase 8 memory layer is wired, routed and deployed — component by component, with mermaid diagrams, from "in-process scratch notes" to the production two-tier topology.*

> Phase 8 is the first phase that gives the platform a **stateful dependency**: everything before
> it either returned a value or wrote to the database. Memory introduces a second, faster,
> self-expiring store, so the interesting infrastructure questions here are: which tier is a hard
> dependency and which is optional, how the two are configured identically on a laptop and in the
> cloud, and what happens when one of them is down.

---

## Starting point — infrastructure after Phase 7

```mermaid
graph TB
    subgraph Host["Developer machine / single container"]
        BE["FastAPI :8000<br/>backend/app · agents/ · tools/"]
        DB[(SQLite ./data/support.db<br/>or Postgres)]
        RD[(fakeredis in-process<br/>or Redis :6379)]
        VS[(vector store<br/>in-memory)]
    end
    FE[Next.js :3000] -->|HTTP| BE
    BE --> DB
    BE --> RD
    BE --> VS
    subgraph NotYet["Not built"]
        MEM[Memory layer]
    end
    style MEM stroke-dasharray: 5 5
```

Redis already existed in the stack — P3 used it for the rate limiter and P7-3 for nothing at all.
Phase 8 is its **second consumer**, and the first whose data is not disposable-by-accident.

Ports in play are unchanged: **:3000** frontend, **:8000** backend, **:6379** Redis, **:6333**
Qdrant (cloud only). Phase 8 adds **zero new ports and zero new containers.**

---

## P8-1 — Short-term tier: one client, one facade, per-key TTL

The short-term tier reuses the existing Redis connection factory (`backend/app/core/redis.py`),
so there is exactly one Redis client per process, shared with the rate limiter.

```mermaid
graph LR
    subgraph Proc["One Python process (the backend)"]
        RL["Rate limiter (P3)"] --> CLIENT["get_redis()<br/>fakeredis | Redis"]
        KS["search_knowledge<br/>(retrieval cache)"] --> STM["ShortTermMemory<br/>memory/short_term.py"]
        STM --> CLIENT
    end
    CLIENT --> RD[(Redis :6379<br/>fakeredis in-process in tests)]
    style STM fill:#e3f2fd
```

| Concern | P8-1 answer |
|---|---|
| Connection | One shared client via `get_redis()`; the facade never opens its own |
| Client lifecycle | Process-wide singleton (`get_short_term_memory` / `reset_short_term_memory`) so tests can swap it |
| Keys | `memory:conv:{ticket_id}` · `memory:wf:{ticket_id}` · `rag:{mode}:{category}:{top_k}:{query}` |
| Expiry | Per-key TTL set on every write (`expire`), 24h / 24h / 300s. **No cleanup job, no cron, no sweeper** |
| Persistence | `DEMO_MODE` uses in-process `fakeredis`; production points `REDIS_URL` at Redis |
| Failure | The facade never raises — a dead Redis degrades recall, it does not fail the request |
| Config surface | Only the existing `REDIS_URL`; no new environment variable |

Two infrastructure decisions worth defending:

1. **No pipeline.** The facade uses plain `rpush` + `ltrim` + `expire` + `llen` because
   `fakeredis` has no `pipe()`. A facade that cannot run offline is a facade nobody tests; the
   extra round-trips are irrelevant at this volume, and the offline property is not.
2. **TTL is set on every write, never once.** If the process restarts, a key that was written
   without an TTL would live forever. Setting it per write makes that impossible.

---

## P8-2 — Long-term tier: the database, not a new store

The long-term tier adds **no storage at all**. It writes to the existing `customer_memory` table
through the existing `CustomerMemoryRepository`, using a session the caller supplies.

```mermaid
graph TD
    subgraph Proc["One Python process (the backend)"]
        LT["LongTermMemory(session)<br/>memory/long_term.py"] --> REPO["CustomerMemoryRepository<br/>backend/app/repositories/"]
        LT --> SCRUB["scrub()<br/>backend/app/core/guardrails.py (P7-4)"]
    end
    REPO --> DB[(SQLite / Postgres<br/>customer_memory)]
    style LT fill:#e8f5e9
```

| Concern | P8-2 answer |
|---|---|
| Storage | Existing table, existing repository, existing connection pool. Nothing to provision |
| Session ownership | **The caller passes the session.** The facade never opens or closes one, so it joins the caller's transaction instead of creating a second one |
| Singleton | Deliberately **none** — a session is per-request state; a process-wide facade would leak transactions between requests |
| Isolation | Every query is `WHERE customer_id = ?`; recall is clamped to 10 rows |
| Failure | A database error returns `[]`; recall never raises |
| Schema change | None. The table shipped in P2 with `kind`, `content`, `ticket_id`, `created_at` |

The asymmetry with the short-term tier is the point: **the long-term facade is stateless and
request-scoped; the short-term one is stateless and process-scoped.** Sharing a singleton pattern
between them would have been a transaction bug waiting to happen.

---

## P8-3 — The service layer: dependency direction, not deployment

`memory/memory_service.py` is import wiring only. Its infrastructure content is the
**dependency direction** it enforces.

```mermaid
graph TD
    AG["Phase 10 agents/graph.py<br/>(future caller)"] --> MS["memory/memory_service.py"]
    MS --> ST["memory/short_term.py"]
    MS --> LT["memory/long_term.py"]
    LT --> REPO["backend/app/repositories/"]
    LT --> GR["backend/app/core/guardrails.py"]
    ST --> RD["backend/app/core/redis.py"]
    MS -.->|"MUST NOT import"| AG2["agents/"]
    style MS fill:#fff3e0
    style AG2 stroke-dasharray: 5 5
```

| Concern | P8-3 answer |
|---|---|
| Call sites | Two graph nodes, one each: `customer_context` (read), `memory_update` (write) |
| Transaction boundary | `record_resolution` commits **before** clearing short-term state — a crash in between leaves durable notes and an empty scratch copy, the safe direction |
| Failure asymmetry | Read never raises; write reports `stored` / `skipped` |
| Injection point | Both functions accept an optional `short_term` facade so tests inject `fakeredis` without monkeypatching |
| Imports | `memory/` imports `backend/app/`, never `agents/` (CLAUDE.md §4.2) — asserted by a test that parses the module's AST |

---

## End state — where Phase 8 lives in the deployed stack

```mermaid
graph TB
    subgraph Cloud["Production topology (Phase 14)"]
        subgraph Web["Frontend container"]
            FE[Next.js :3000]
        end
        subgraph Api["Backend container"]
            FAST[FastAPI :8000]
            MS["memory_service.py<br/>recall · record"]
            STM["short_term.py"]
            LTM["long_term.py"]
            GR["guardrails.py"]
            FAST --- MS
            MS --- STM
            MS --- LTM
            LTM --- GR
        end
        PG[(Postgres / Supabase<br/>customer_memory)]
        RD[(Redis :6379<br/>TTL keys)]
        RL[LLM provider]
    end
    FE -->|HTTPS · JWT| FAST
    FAST --> PG
    STM -->|REDIS_URL| RD
    LTM -->|DATABASE_URL| PG
    FAST --> RL
    style STM fill:#e3f2fd
    style LTM fill:#e8f5e9
```

The memory layer ships **inside the backend container** — no sidecar, no separate memory service,
no extra port:

1. **Two datastores, both already in the topology.** Redis and Postgres were provisioned in P3;
   memory is a consumer of both, so deployment surface is unchanged.
2. **Optional vs required, decided per tier.** A Redis outage degrades recall — the platform keeps
   answering. A Postgres outage on write loses new notes but never corrupts existing ones, because
   the commit boundary sits before the scratch clear.
3. **Same code, both modes.** `DEMO_MODE` runs SQLite + `fakeredis`; production runs Postgres +
   Redis. The memory code branches on neither — it receives a session and a client either way.

### Operational notes

| Question | Answer |
|---|---|
| How do you clear memory for a customer? | `LongTermMemory.clear(customer_id)` — deletes only that customer's rows |
| How do you flush the scratch tier? | `ShortTermMemory.clear_all(ticket_id)`; otherwise keys expire on their own |
| What would you alert on? | `stored == 0 && skipped > 0` on a *new* ticket means de-duplication is over-matching; a rising `available.long_term == false` rate means the database is failing |
| What is the memory growth profile? | Bounded: three notes per resolved ticket, ten recalled, no TTL on the table. A long-lived customer plateaus, not grows |
| Cache invalidation? | Time-based only (300s). No write-time invalidation exists because knowledge re-indexing is an admin action (P5), not a per-ticket event |

What Phase 8 leaves for later infrastructure phases: nothing to deploy. The one new operational
concept is the **per-key TTL**, and the store enforces it without a job, a cron entry, or a
cleanup endpoint to forget.