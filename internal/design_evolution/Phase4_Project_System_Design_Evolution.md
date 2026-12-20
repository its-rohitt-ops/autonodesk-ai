# Phase 4 — System Design Evolution

> How the design of the support API moved from "a rough idea" to "a contract three
> codebases can build against" — and why each step was necessary.

---

## Starting point (end of Phase 3)

At the end of Phase 3 we had a **running** backend that answered almost nothing.

```mermaid
graph TD
    subgraph Running["FastAPI app :8000"]
        MW["Middleware stack<br/>CORS → RequestId → RateLimit → Audit"]
        AUTH["Auth router<br/>POST /auth/demo-login<br/>GET /auth/me"]
        HLTH["Health routes<br/>/health, /live, /ready"]
    end

    DB[("SQLite / Postgres<br/>16 tables<br/>SQLAlchemy models")]
    REPO["Repositories<br/>14 repository classes"]
    REDIS[("Redis / fakeredis<br/>rate-limit counters")]

    MW --> AUTH
    MW --> HLTH
    AUTH --> DB
    AUTH --> REDIS
    REPO -.->|"built, never called<br/>from HTTP"| DB

    style REPO stroke-dasharray: 5 5
```

**The gap.** Phase 2 built 14 repository classes — `TicketRepository`,
`CustomerRepository`, and so on — with methods like `list_by_status`, `search`,
`get_by_reference`. **None of them were reachable from HTTP.** The repositories were
complete and tested, and no request could touch them.

So Phase 4 had two jobs, and only the first was in scope for P4-1:

1. **Decide what HTTP would expose** (P4-1 — this document's subject).
2. Build the routers that expose it (P4-2 tickets, P4-3 customers).

---

## Design Step 0: the temptation

The obvious way to do P4-1 was to skip it. The repositories already exist, so the
"natural" move is to open `tickets.py`, write four routes that call them, and call it
done. That is maybe ninety minutes of work.

It is also the wrong move, and here is why it matters enough to write down.

Three codebases will eventually touch this data:

| Codebase | When | What it needs to know |
|---|---|---|
| Backend routers | Phase 4.2 / 4.3 | What to return, what to reject |
| Frontend types | Phase 12 | What fields exist, what's nullable |
| Tests | Every phase | What correct looks like |

If the routers are written first, they *become* the de-facto contract — silently, by
accident, in whatever shape was easiest that afternoon. The frontend then discovers
`ticket.reference` when it wanted `ticket_number`, and `severity` is `None` for a
brand-new ticket and nobody said so.

**The decision at Step 0:** write the contract first. P4-1 produces no router code.
It produces a document that the next two tasks are measured against.

```mermaid
graph LR
    R["Repositories<br/>(exist, tested, unreachable)"]
    C["CONTRACT<br/>docs/API_TICKETS_CUSTOMERS.md"]
    BE["Routers<br/>P4-2, P4-3"]
    FE["Frontend types<br/>Phase 12"]
    T["Tests"]

    R --> C
    C --> BE
    C --> FE
    C --> T

    style C fill:#ffe6b3,stroke:#d4a017,stroke-width:3px
```

---

## Design Step 1: the error contract

### The simplest design that could work

Every failure returns `500` with whatever exception message Python produced. FastAPI
does this by default for unhandled errors, and it takes zero effort.

### Why we rejected it

- It leaks internals. A `500` from a missing foreign key tells a stranger our table
  names.
- It makes the frontend unable to react. "Not found" and "not allowed" and "bad input"
  all look the same, so the UI can't show the right message.
- It can't be tested. There is nothing to assert against.

### The design we chose

**One shape, five meanings.** Every error in the entire system is:

```json
{ "detail": "ticket not found" }
```

| Code | Meaning | Frontend behaviour |
|---|---|---|
| 400 | You sent something invalid | Show the sentence, let them fix the form |
| 401 | Who are you? (no/forged token) | Send to login |
| 403 | We know you; your role can't | Disable the button, explain why |
| 404 | It isn't there | Show "not found", offer a search |
| 409 | It's there, but not now | Explain the state, offer the next step |

The subtle part: **400 vs 404.** A `POST /tickets` naming a customer that doesn't exist
is **404**, not 400. The request is perfectly well-formed; the thing it names is
absent. Getting this right means the frontend can distinguish "your form is broken"
from "that customer was deleted."

### The 422 decision

FastAPI's request-body validation returns **422** with a nested `errors[]` array — a
different shape from every other error we produce. Two options:

- **Accept 422** and have two error shapes. FastAPI validates for free.
- **Reject 422** and validate by hand in the service layer. One shape everywhere.

We chose the second, and the contract says so explicitly: *"We return 400, not 422,
for a bad enum or empty string."* The cost is writing the validation. The benefit is
that a frontend developer can write **one** error handler and never think about it
again.

```mermaid
graph TD
    REQ["Incoming request"] --> V{"Validate"}
    V -->|"bad enum / blank"| E400["400 · one detail string"]
    V -->|"well-formed"| EX{"Does it exist?"}
    EX -->|"no"| E404["404 · one detail string"]
    EX -->|"yes"| ST{"Right state?"}
    ST -->|"no"| E409["409 · one detail string"]
    ST -->|"yes"| OK["200 / 201 / 202"]

    E400 --> F["{ detail: string }"]
    E404 --> F
    E409 --> F

    style F fill:#d4edda,stroke:#28a745
```

One exit shape. Three doors into it.

---

## Design Step 2: the identifier question

### The problem

A ticket has two identities:

- A **UUID**: `02251e14-39e0-502a-8666-41c005e58777` — good for machines, terrible for
  humans.
- A **reference**: `CD-1001` — good for humans, on a screenshot, in an email subject.

An agent reading a ticket in their inbox will never copy a UUID. They will type or
paste `CD-1001`.

### Options

| Option | Cost | Verdict |
|---|---|---|
| UUID only | Agents can't use the API by hand; support can't reference tickets in email | Rejected |
| Reference only | Requires sequence generation on create; leaks volume ("you're ticket #4,821") | Rejected |
| **Accept both on the same route** | One `or_` clause in the lookup | **Chosen** |

### What we built

`GET /tickets/{id}` matches **either**. Both columns are unique, so one query with an
`or_` returns the right row and there is no ambiguity to resolve.

```mermaid
graph LR
    A["GET /tickets/CD-1001"] --> Q["SELECT ... WHERE id = :x<br/>OR reference = :x"]
    B["GET /tickets/02251e14-..."] --> Q
    Q --> R["200 · same ticket"]
    C["GET /tickets/CD-9999"] --> Q
    Q --> D["404 · ticket not found"]

    style R fill:#d4edda,stroke:#28a745
    style D fill:#f8d7da,stroke:#dc3545
```

Same reasoning applies to customers, and the contract tests it explicitly:
`GET /customers/CD-9999` (a *ticket* reference passed where a customer id belongs)
must return 404, not accidentally match something.

---

## Design Step 3: the create-boundary

### The question

`POST /tickets` creates a ticket. Should it also start the AI workflow?

It would be convenient. The ticket appears and instantly gets a diagnosis. For a demo
that's impressive.

### The case against

| Concern | What happens if create auto-runs |
|---|---|
| Money | Every ticket — including "I'd like dark mode" — spends LLM budget |
| Load | A bulk import of 5,000 tickets fires 5,000 concurrent workflows |
| Control | The agent can't read the ticket before the AI commits to an answer |
| Failure | If the workflow crashes, the ticket creation also failed |
| Retries | Re-importing duplicates re-runs everything, paying again |

### The design we chose

**Two steps, deliberately separate.**

```mermaid
sequenceDiagram
    participant A as Agent
    participant API as Ticket API
    participant DB as Database
    participant W as Workflow (Phase 10)

    A->>API: POST /tickets
    API->>DB: insert ticket (status=new, category=null, severity=null)
    API->>DB: insert first ticket_message
    API-->>A: 201 · Ticket

    Note over A,W: Deliberate pause.<br/>The agent reads the ticket.

    A->>API: POST /tickets/CD-1014/run
    API->>DB: insert workflow_runs row
    API-->>A: 202 · { workflow_id, status: "running" }
    API->>W: start in background
```

Three consequences fall out of this, and they're the reason the decision is worth
writing down:

1. **`category` and `severity` are `null` on a fresh ticket.** The contract says so,
   and the tests assert it. The workflow fills them (F2/F3, Phase 9) — the API never
   guesses.
2. **`201` and `202` mean different things.** 201 = "I made a record." 202 = "I
   accepted work that isn't finished." A frontend can tell them apart and show the
   right thing.
3. **Creating a ticket can never fail because of the AI.** The two failures are
   isolated.

---

## Design Step 4: the duplicate-run problem

### The problem

Two agents open the same ticket. Both click "Run AI workflow." Now what?

Without a rule: two `workflow_runs` rows, two LangGraph executions, two LLM bills, and
two resolution plans that may contradict each other — one says "refund," the other
says "no refund is due." Whichever finishes last wins, and nobody knows which that
was.

### The design

**One ticket has at most one live run.** The `/run` route checks the ticket's latest
run and refuses if it's already doing something.

| State of the latest run | Response | Why |
|---|---|---|
| none | **202** | Nothing running, start one |
| `running` | **409** "workflow is already running" | It's working; wait |
| `waiting_for_approval` | **409** "workflow is waiting for approval" | A human has the ball; don't steal it |
| ticket `resolved` / `closed` | **409** "ticket is already resolved" | Finished cases aren't re-run by a button |

```mermaid
stateDiagram-v2
    [*] --> no_run
    no_run --> running: POST /run → 202
    running --> waiting_approval: human_approval node
    waiting_approval --> running: approve / reject
    running --> completed
    running --> escalated

    running --> running: POST /run → 409
    waiting_approval --> waiting_approval: POST /run → 409
    completed --> completed: POST /run → 409

    style running fill:#fff3cd
    style waiting_approval fill:#f8d7da
```

### The timing subtlety

The workflow doesn't exist yet — it arrives in Phase 10. So this rule is **specified
in P4-1 and enforced in Phase 10**. The contract states the 409s now, in writing, and
the Phase 4 tests document the intent. This is the contract doing its job: the rule
was decided when the cheapest moment to decide it was *before* the code.

If we'd left it to Phase 10, the implementer would have made the call under time
pressure, probably the wrong one, and nobody would have remembered there was a choice.

---

## Design Step 5: the vocabulary boundary

### The observation

Phase 2 named the database columns after what they store. Phase 12 will name the
frontend fields after what they mean. Those are not the same words.

| Database (`entities.py`) | Wire (`API`) | Why they differ |
|---|---|---|
| `tickets.reference` | `ticket_number` | "reference" is storage-speak |
| `ticket_messages.author_type` | `role` | the UI shows a role badge |
| `ticket_messages.is_internal` | `internal` | boolean prefix is noise on the wire |
| `customer_memory.kind` | `memory_type` | `kind` collides with nothing, but reads vague |
| `customer_memory.ticket_id` | `source_ticket_id` | "which ticket produced this note" |
| `subscriptions.monthly_price` | `mrr` | the business term |
| `subscriptions.expires_at` | `renews_at` | the business meaning |
| `workspaces.storage_used_bytes` | `storage_used_gb` | humans think in gigabytes |

### The design: a translation table, in one place

The naive alternative is to rename the database columns to match the wire. Rejected:
it makes the schema describe the UI, so a UI change becomes a migration, and the
`tests/unit/test_schema_parity.py` check (which diffs models against
`database/schema.sql`) would need rewriting.

The design we chose keeps both vocabularies and puts a **single mapping table** in the
contract (§5 of `API_TICKETS_CUSTOMERS.md`) listing every renamed field and every
derived one. That table is the only place the two worlds meet, so:

- Change the UI → look up one row.
- Change the schema → look up one row.
- Add a field → it appears in the table or it doesn't ship.

```mermaid
graph LR
    subgraph DB["Database vocabulary"]
        D1["reference"]
        D2["author_type"]
        D3["storage_used_bytes"]
        D4["monthly_price"]
    end

    M{{"MAPPING TABLE<br/>API_TICKETS_CUSTOMERS.md §5"}}

    subgraph WIRE["Wire vocabulary"]
        W1["ticket_number"]
        W2["role"]
        W3["storage_used_gb"]
        W4["mrr"]
    end

    D1 --> M --> W1
    D2 --> M --> W2
    D3 --> M --> W3
    D4 --> M --> W4

    style M fill:#ffe6b3,stroke:#d4a017,stroke-width:3px
```

### Derived fields

Some wire fields are **not columns at all**. The contract names where each comes from,
so the implementer doesn't guess:

| Wire field | Derived from |
|---|---|
| `escalation_required` | `escalation is not null OR severity in (high, critical)` |
| `approval_status` | the ticket's latest `approval_requests` row, else `"not_required"` |
| `customer.status` | from `subscriptions.status` + `expires_at` (expired → `churned`) |
| `storage_*_gb` | `bytes / 1_000_000_000`, rounded to 2 decimals |
| `author_name` | join `profiles.full_name`, or the customer's name, or `"system"` |
| `tags` | `[]` — no column exists yet; returns empty until a migration adds it |

`customer_name` on a ticket list is the one that would cause an N+1 if done naively:
20 tickets means 20 extra queries. The contract says "one join, no N+1," and the
repository already supports it.

### The never-exposed list

The mapping table also lists what never leaves the process:

- `profiles.is_active` — internal account state.
- The JWT signing secret.
- `workflow_runs.thread_id` — the LangGraph checkpointer's internal key.
- `workflow_runs.state` as raw JSON — the API returns the *shaped* `WorkflowState`, not
  the blob the graph writes.

---

## Design Step 6: pagination

### The design

Every list route returns the same envelope, so the frontend writes one pager and never
again:

```ts
type Page<T> = { items: T[]; total: number; page: number; page_size: number }
```

Three rules that sound obvious and are usually forgotten:

1. **`total` is the filtered count**, not `len(items)`. Otherwise "page 2 of 7" is
   impossible and the UI lies.
2. **`page_size` is capped at 100.** A client asking for 10,000 rows gets 100.
   Uncapped, one `?page_size=1000000` is a self-inflicted denial of service.
3. **An out-of-range page returns 200 with `items: []`**, not 404. The page exists;
   it's just empty. 404 would make the frontend think the resource vanished.

### Why page and not cursor

Cursor pagination (a `next_cursor` token) is faster on huge tables because it avoids
`OFFSET` scans. Rejected for v1 because the UI is a numbered table, and cursors don't
give you "jump to page 5." Recorded in the contract's open-decisions table with the
trigger for revisiting: past ~100k tickets, or when `OFFSET` shows up in a slow query.

---

## Final architecture (end of P4-1)

```mermaid
graph TD
    subgraph Contract["P4-1 deliverable"]
        AC["docs/API_CONTRACT.md<br/>route inventory"]
        TC["docs/API_TICKETS_CUSTOMERS.md<br/>field detail, errors, RBAC,<br/>mapping table, 16 tests"]
        AC --> TC
    end

    subgraph Exists["Already built (P1–P3)"]
        SEC["security.py<br/>require_role"]
        MW["Middleware stack"]
        MODELS["16 SQLAlchemy models"]
        REPO["14 repositories"]
        SEED["seed_service<br/>13 tickets, 8 customers"]
    end

    subgraph Future["Not built yet"]
        TR["tickets.py router<br/>P4-2"]
        CR["customers.py router<br/>P4-3"]
        TY["frontend/lib/types.ts<br/>Phase 12"]
    end

    TC -.->|"defines"| TR
    TC -.->|"defines"| CR
    TC -.->|"defines"| TY

    TR --> SEC
    CR --> SEC
    TR --> REPO
    CR --> REPO
    REPO --> MODELS
    SEED --> MODELS

    style TC fill:#ffe6b3,stroke:#d4a017,stroke-width:3px
    style TR stroke-dasharray: 5 5
    style CR stroke-dasharray: 5 5
    style TY stroke-dasharray: 5 5
```

Dashed boxes are things that do not exist yet. That is the point of P4-1: the shape is
fixed, the code is not.

### Key metrics

| Metric | Value |
|---|---|
| Routes specified | 12 (7 ticket, 2 customer, 3 workflow-adjacent) |
| Error codes pinned | 5 (400, 401, 403, 404, 409) |
| Fields mapped DB → wire | 20+ |
| Tests written as assertions, not code | 16 |
| Lines of router code | 0 |
| Fixed enums | 5 (10 categories, 7 statuses, 4 severities, 4 channels, 4 plans) |

---

## What was built next (P4-2, P4-3)

| Task | What it builds | Measured against | Status |
|---|---|---|---|
| **P4-2** | `backend/app/api/tickets.py`, `schemas/ticket.py`, `services/ticket_service.py` | §3, §5, §7 of the contract | Completed ✅ |
| **P4-3** | `backend/app/api/customers.py`, `services/customer_service.py` | §4, §5, §7 of the contract | Completed ✅ |
| **P12** | `frontend/lib/types.ts` | §2, §4 type blocks, copied verbatim | Phase 12 (future) |

The exit criterion for the phase is the one written in `PLAN_PHASE.md`: *contract,
schemas, and the future `frontend/lib/types.ts` shapes are written together for every
route added here.* P4-1 satisfies the contract half. P4-2 and P4-3 satisfy the rest.

---

### P4-3 · Customer API — completed

**What we built:**

```text
backend/app/api/customers.py            — 2 routes, viewer-guarded
backend/app/services/customer_service.py — business logic + validation
backend/tests/api/test_customers.py     — 18 tests, all passing
```

**Design decisions in the build:**

1. **Read-only endpoints** — no mutations, no `ToolPolicy`, no approval gate. Per
   contract §4 the customer endpoints are read-only. A viewer can read customers
   (they don't touch money or accounts), so `require_role(Role.VIEWER)` guards both
   routes. Unlike `tickets.py` where mutations need agent-level access, customers
   have no write operations.

2. **Sync database access via `run_in_threadpool`** — the customer service uses a
   sync `Session(get_sync_engine())` wrapped in `run_in_threadpool`, exactly the same
   pattern as `ticket_service.py`. This avoids the `MissingGreenlet` error that
   greenlet-based sync IO causes inside `async def` routes with an async engine.

3. **Hand validation returning 400** (not FastAPI's default 422) — the contract §5
   requires `{"detail": "..."}` error shape. A `CustomerServiceError` exception wraps
   validation failures with the exact message and a status code. The route catches it
   and returns a `JSONResponse` with the matching shape.

4. **Search cap at 200 rows** — defensive, not a contract limit. Case-insensitive LIKE
   across name/email/company prevents runaway queries. 200 is well above the demo's 8
   customers but caps the damage on a large production dataset.

5. **Customer detail is one request** — subscription, workspace, 5 recent tickets, and
   up to 20 memory notes are all loaded in one call (`get_customer_detail`). The
   frontend's "who am I talking to?" panel hits the API once, not five times.

**Final architecture (end of Phase 4):**

```mermaid
graph TD
    subgraph Contract["P4-1 deliverable"]
        AC["docs/API_CONTRACT.md<br/>route inventory"]
        TC["docs/API_TICKETS_CUSTOMERS.md<br/>field detail, errors, RBAC"]
        AC --> TC
    end

    subgraph Built["Routers built (P4-2, P4-3)"]
        TR["tickets.py<br/>5 routes (list, get, create,<br/>run, events)"]
        CR["customers.py<br/>2 routes (list, detail)"]
        TS["ticket_service.py<br/>business logic"]
        CS["customer_service.py<br/>business logic"]
    end

    subgraph Exists["Already built (P1–P3)"]
        SEC["security.py<br/>require_role"]
        MW["Middleware stack"]
        MODELS["16 SQLAlchemy models"]
        REPO["14 repositories"]
        SEED["seed_service<br/>13 tickets, 8 customers"]
    end

    TC -.->|"defines"| TR
    TC -.->|"defines"| CR
    TR --> TS
    CR --> CS
    TS --> REPO
    CS --> REPO
    TR --> SEC
    CR --> SEC
    REPO --> MODELS
    SEED --> MODELS

    style TC fill:#ffe6b3,stroke:#d4a017,stroke-width:3px
```

### Key metrics (end of Phase 4)

| Metric | Value |
|---|---|
| Routes specified | 12 (7 ticket, 2 customer, 3 workflow-adjacent) |
| Routes built | 7 (5 ticket, 2 customer) |
| Error codes pinned | 5 (400, 401, 403, 404, 409) |
| API tests passing | 88 (14 auth + 17 health + 36 ticket + 18 customer + 3 misc) |
| Lines of router code | ~200 (tickets.py 111 + customers.py 111) |
| Fixed enums | 5 (10 categories, 7 statuses, 4 severities, 4 channels, 4 plans) |