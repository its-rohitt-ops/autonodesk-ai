# Phase 8 — Project System Design Evolution

*How the CloudDesk memory design evolves through P8-1 → P8-3, from "every ticket is a stranger's first ticket" to a two-tier memory with one entry point, scrubbed writes and a hard per-customer boundary.*

> Phase 8 is the memory phase. Its starting point is a platform with no recollection at all —
> the third call about the same bug looks identical to the first; its ending point is a platform
> that recalls prior notes and files new ones, without ever letting a memory failure break a
> ticket or one customer's notes leak into another's answer.

---

## Starting point — what exists before Phase 8

After Phases 1–7 the platform has a secured API, persistence, identity, a knowledge pipeline, a
guarded tool registry, deterministic rules and four safety guards. But nothing remembers:

```mermaid
graph LR
    subgraph Before["The state before Phase 8"]
        T[Ticket] --> S[(Database)]
        T --> W[Workflow runs]
        W --> R[Reply drafted]
        W -.->|state lost| X[Nothing retained]
    end
    W1[Every ticket treated as new]
    W2[Repeated runs duplicate<br/>their notes forever]
    W3[A secret pasted in a ticket<br/>could be stored as-is]
    W4[Same expensive lookup<br/>re-run for every ticket]
    style Before fill:#ffebee
```

The problems this phase must solve (PLAN_PHASE Phase 11, CLAUDE.md §7.5, F4/F11/N7):

1. **F4** — the agent needs prior notes *and* the current conversation before investigating.
2. **F11** — every completed run must write a summary and update customer memory.
3. **N7** — stored notes must never contain secrets, and never another customer's data.

Design decisions taken up front:

1. **Two tiers, different lifespans.** Short-term (Redis, TTL) for one run; long-term (database,
   no TTL) for a customer's history. Never one store for both — the risk profiles differ.
2. **Only the memory layer writes memory.** Nothing outside `memory/` touches `customer_memory`
   or the short-term keys (CLAUDE.md §4.2).
3. **Read is best-effort, write is honest.** Recall never raises; a write reports what it stored
   and skipped.
4. The `customer_memory` table and the retrieval-cache key shape (`rag:{mode}:{category}:{top_k}:{query}`)
   are already fixed by earlier phases — this phase implements to them, it does not redesign them.

---

## P8-1 — Short-term Redis facade

### Simplest design that works

Store the conversation in Redis under one key per ticket. Read it back when needed.

```mermaid
graph LR
    A[Workflow node] -->|rpush| K[(memory:conv:{ticket_id})]
    K -->|lrange| A
    style K fill:#fff9c4
```

### Why that is not enough

| Gap | Consequence |
|---|---|
| No expiry | The store grows without limit; old tickets' scratch notes live forever |
| No workflow state | The graph cannot resume mid-run |
| No cache | The same expensive knowledge lookup re-runs for every ticket with the same problem |
| Direct Redis calls scattered through the workflow | Key naming drifts; every caller re-implements expiry |

### The design we built

```mermaid
graph TD
    subgraph STM["P8-1 design (built): memory/short_term.py"]
        direction TB
        SVC[Workflow / services] --> F[ShortTermMemory facade]
        F --> C1["memory:conv:{ticket_id}<br/>list · TTL 24h"]
        F --> C2["memory:wf:{ticket_id}<br/>JSON · TTL 24h"]
        F --> C3["rag:{mode}:{category}:{top_k}:{query}<br/>JSON · TTL 300s"]
        F --> P["rpush + ltrim + expire + llen<br/>(no pipeline: fakeredis lacks pipe)"]
    end
    subgraph RULES["Failure policy"]
        R1[Never raises] --> R2[Corrupt JSON is deleted,<br/>then read as a miss]
    end
    style C3 fill:#e3f2fd
    style R2 fill:#fff3e0
```

Properties worth defending in an interview:

- **Three keys, three lifespans.** Conversation and workflow state expire in 24 hours; the
  retrieval cache in 300 seconds. Expiry is per-key and automatic — no cleanup job exists.
- **The cache has no `memory:` prefix**, because CLAUDE.md §7.5 fixes its shape. The query is the
  *last* segment so colons inside the query text cannot break key parsing.
- **Plain `rpush` + `ltrim` + `expire` + `llen`** instead of a pipeline: `fakeredis` has no `pipe`,
  and a facade that cannot be tested offline is a facade that will not be tested.
- **Corruption is self-healing.** A bad cached value is deleted, then read as a miss, so it can
  never be served repeatedly.

Wired into the one place retrieval actually happens: `search_knowledge` gained `use_cache: bool =
True` and reports `took_ms == 0.0` on a cache hit — an honest zero, not a faked measurement.

---

## P8-2 — Long-term customer memory

### Simplest design that works

Insert a note per run; select the customer's notes when needed.

```mermaid
graph LR
    A[Completed run] -->|INSERT| M[(customer_memory)]
    M -->|SELECT WHERE customer_id| A
    style M fill:#fff9c4
```

### Why that is not enough

| Gap | Consequence |
|---|---|
| No scrubbing | A card number pasted in a ticket is stored permanently (N7 violated) |
| No de-duplication | Re-running a ticket duplicates its notes every time |
| Unbounded recall | A customer with 1,000 notes floods the prompt |
| Note shape undefined | Recall cannot render the three notes a reader expects |

### The design we built

```mermaid
graph TD
    subgraph LTM["P8-2 design (built): memory/long_term.py"]
        direction TB
        IN[record_resolution input] --> N["_number_steps<br/>first 3 steps only"]
        N --> D["_is_duplicate<br/>per customer + kind,<br/>whitespace/case normalised"]
        D -->|duplicate| SKIP[skipped++]
        D -->|new| SC["_scrub via P7-4 scrub()<br/>clamp to 2000 chars"]
        SC -->|secret-only note| DROP[marker kept,<br/>value dropped]
        SC --> ROW[(customer_memory)]
        ROW --> RC["recall(customer_id, limit<=10, kind)<br/>ORDER BY created_at DESC"]
    end
    style D fill:#e8f5e9
    style SC fill:#fff3e0
    style RC fill:#e3f2fd
```

The three notes one completed run writes:

| Note | Kind | Content |
|---|---|---|
| 1 | `past_issue` | One line: what was wrong |
| 2 | `troubleshooting` | The **first three** steps tried, not all of them |
| 3 | `note` | What finally resolved it |

Boundary properties:

- **Every write is scrubbed.** `scrub()` is the P7-4 guard — one implementation, no second
  opinion about what counts as a secret.
- **De-duplication is per customer *and* per kind.** The same wording for two customers is two
  notes; the same wording under a different kind is also kept. Only an exact repeat is skipped.
- **Recall is clamped and scoped.** `limit` is capped at `MAX_RECALL_NOTES = 10`; the query is
  always `WHERE customer_id = ?`. A blank customer id returns `[]` rather than "everything".
- **Reads degrade.** A database failure returns `[]`; recall never propagates an exception.

---

## P8-3 — Recall and record service

### Simplest design that works

Let the workflow call both facades directly.

```mermaid
graph LR
    W[Workflow node] --> ST[ShortTermMemory]
    W --> LT[LongTermMemory]
    W -->|must remember to scrub| LT
    style W fill:#ffebee
```

### Why that is not enough

The workflow would have to know: that two tiers exist, which to read first, that a write must be
scrubbed, and that the scratch copy must be cleared once the notes are durable. That is four
pieces of storage knowledge in the orchestration layer — the opposite of CLAUDE.md §4.2.

### The design we built

```mermaid
graph TD
    subgraph MS["P8-3 design (built): memory/memory_service.py"]
        direction TB
        CC[customer_context node] --> RC["recall_customer(session, customer_id)"]
        RC --> LR1["_safe_recall → [] on failure"]
        RC --> ST1["short_term.get_conversation(ticket_id)"]
        LR1 --> OUT["{customer_id, notes, conversation,<br/>note_count, available}"]
        ST1 --> OUT

        MU[memory_update node] --> RR["record_resolution(session, customer_id)"]
        RR --> W2[LongTermMemory.record_resolution<br/>scrub + de-dupe]
        W2 --> CM["session.commit()"]
        CM --> CLR["clear_conversation +<br/>clear_workflow_state"]
    end
    style OUT fill:#e3f2fd
    style CLR fill:#e8f5e9
```

Two doors, deliberately asymmetric:

- **`recall_customer` is gentle** — it returns whatever it can and never raises, so a Redis or
  database outage degrades the answer instead of failing the ticket. `available` says which tiers
  answered, so a thin answer is explainable.
- **`record_resolution` is honest** — it reports `stored` and `skipped`. On a re-run,
  `stored == 0, skipped == 3` is the evidence that de-duplication worked.

It also owns the **commit boundary**: the notes are committed before the short-term state is
cleared, so a crash between the two leaves durable notes behind an empty whiteboard — the safe
direction (extra history, not lost history).

---

## End state — the Phase 8 design

```mermaid
graph TD
    T[Customer ticket] --> CC[customer_context]
    CC --> MS83["P8-3 memory_service<br/>recall_customer"]
    MS83 --> ST81[("P8-1 short_term<br/>Redis · TTL 24h / 300s")]
    MS83 --> LT82[("P8-2 long_term<br/>customer_memory")]
    MS83 --> AG[AI investigates<br/>with history]
    AG --> HUMAN[Human approval]
    HUMAN --> MU83["P8-3 record_resolution<br/>scrub · de-dupe · commit"]
    MU83 --> LT82
    MU83 --> CLR[Clear short-term<br/>for this ticket]
    CLR --> ST81

    style ST81 fill:#e3f2fd
    style LT82 fill:#e8f5e9
    style MS83 fill:#fff3e0
```

What Phase 8 hands to later phases:

| Piece | Consumed by |
|---|---|
| `recall_customer` | P10 `customer_context` node (F4) |
| `record_resolution` | P10 `memory_update` node (F11) |
| `ShortTermMemory` retrieval cache | `search_knowledge`, RAG hot path |
| `build_cache_key` | P11 evaluation runs, cache invalidation |

The phase closes the contract: **recall before you investigate, scrub and de-duplicate before you
file, clear the scratch copy once the note is durable** — and Phase 10 (the graph) is unblocked.