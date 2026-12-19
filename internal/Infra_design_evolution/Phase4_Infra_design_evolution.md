# Phase 4 — Infrastructure Design Evolution

> How requests are routed, wired and containerised in the Support API phase — from
> the running skeleton of Phase 3 to the fully-wired three-tier deployment.

---

## Starting point (end of Phase 3)

At the end of Phase 3 the app ran, but only answered health checks and auth.

```mermaid
graph TD
    subgraph Host["Localhost :8000"]
        CORS["CORSMiddleware"]
        RID["RequestIdMiddleware"]
        RL["RateLimitMiddleware"]
        AUD["AuditMiddleware"]
        AUTH["auth router"]
        HLTH["health routes"]
    end

    SQLITE[("SQLite<br/>data/support.db")]
    FAKE[("fakeredis<br/>in-process")]

    CORS --> RID --> RL --> AUD --> AUTH
    AUD --> HLTH
    AUTH --> SQLITE
    RL --> FAKE

    style FAKE stroke-dasharray: 5 5
```

Two things stand out:

1. **Everything runs in one process on one machine.** No containers, no network hops.
2. **The repositories are unreachable.** Phase 2 built 14 repository classes; nothing
   in the HTTP layer calls them. There is no path from a request to the data.

Phase 4's infrastructure job is to build that path — and to decide what it looks like
when the same code runs in a container on a cloud provider.

---

## Infrastructure Step 1: the request path to data (P4-2 / P4-3)

### The layering rule

`CLAUDE.md` §4.2 pins a strict layering. Each layer may call the one below, never the
one above, and never skip a layer:

```mermaid
graph TD
    API["API layer<br/>backend/app/api/<br/><i>HTTP, validation, auth, RBAC</i>"]
    SVC["Service layer<br/>backend/app/services/<br/><i>orchestrates repos + graph</i>"]
    REPO["Repository layer<br/>backend/app/repositories/<br/><i>all SQL via SQLAlchemy</i>"]
    DB[("Database")]

    API --> SVC --> REPO --> DB

    API -.->|"MUST NOT: contain business rules"| API
    SVC -.->|"MUST NOT: talk HTTP"| SVC
    REPO -.->|"MUST NOT: call LLMs"| REPO

    style API fill:#e7f3ff,stroke:#0d6efd
    style SVC fill:#e7f3ff,stroke:#0d6efd
    style REPO fill:#e7f3ff,stroke:#0d6efd
```

### What each layer owns in Phase 4

| Layer | File (P4-2) | Responsibility |
|---|---|---|
| API | `backend/app/api/tickets.py` | Parse the request, attach `require_role`, return the status code. Nothing else. |
| Service | `backend/app/services/ticket_service.py` | The transaction: validate, insert the ticket, insert the first message, commit. |
| Repository | `backend/app/repositories/repositories.py` *(exists)* | `TicketRepository.get_by_reference`, `.search`, `.list_by_customer`. |
| Model | `backend/app/models/entities.py` *(exists)* | `Ticket`, `TicketMessage`. |

The concrete reason for the split: **the create-ticket transaction must be atomic.**
Ticket row and first message row either both exist or neither does. That belongs in
the service (it spans two repositories), not in the router (which would then own a
database transaction) and not in the repository (which owns one table).

```mermaid
sequenceDiagram
    participant C as Client
    participant MW as Middleware stack
    participant R as tickets.py
    participant G as require_role
    participant S as ticket_service
    participant TR as TicketRepository
    participant MR as TicketMessageRepository
    participant DB as Database

    C->>MW: POST /api/v1/tickets
    MW->>MW: request id, rate limit, audit
    MW->>R: request
    R->>G: check role ≥ agent
    G-->>R: profile (or 403)
    R->>S: create_ticket(dto)
    activate S
    S->>TR: get(customer_id)
    TR->>DB: SELECT
    DB-->>TR: customer or None
    alt not found
        TR-->>S: None
        S-->>R: raise NotFound
        R-->>C: 404 { detail: "customer not found" }
    else found
        S->>TR: insert(Ticket status=new)
        S->>MR: insert(first message)
        S->>DB: COMMIT (one transaction)
        S-->>R: Ticket
        R-->>C: 201 Ticket
    end
    deactivate S
    MW->>MW: audit log writes actor, action, duration
```

Note where the audit row comes from: **the middleware**, not the route. Phase 3 built
that; Phase 4 gets it for free on every mutating route. No route writes an audit
record.

---

## Infrastructure Step 2: routing — one router per resource

### The design

FastAPI organises routes into `APIRouter` objects. Phase 3 added one (`auth_router`).
Phase 4 adds one per resource, each mounted under `/api/v1`:

```mermaid
graph LR
    APP["FastAPI app<br/>main.py"]

    subgraph Routers["Routers (each an APIRouter)"]
        A["auth_router<br/>/api/v1/auth"]
        T["tickets_router<br/>/api/v1/tickets"]
        CU["customers_router<br/>/api/v1/customers"]
    end

    H["health routes<br/>(no prefix, on the app)"]

    APP --> A
    APP --> T
    APP --> CU
    APP --> H

    style H stroke-dasharray: 5 5
```

Health routes stay on the app itself, un-prefixed and unauthenticated — a load
balancer must reach them without a token. Everything else goes through
`/api/v1`.

`backend/app/api/__init__.py` already declares this intent: *"Phase 4+: tickets,
customers, workflows, knowledge, approvals, escalations, agents, audit."* One router
per resource, imported and mounted in `main.py`.

### Why not one giant router

A single `router.py` with 40 routes would work. Rejected because:

- Ticket routes need `require_role(Role.AGENT)` on six of them and nothing on four.
  Per-router dependencies make that declarative; one file makes it a per-function
  annotation soup.
- The frontend's typed client (Phase 12) is generated per resource.
- Route ownership maps to task ownership: P4-2 owns `tickets.py`, P4-3 owns
  `customers.py`, and neither edits the other's file. That's what lets two branches
  be open at once (`TASKS.md`: *"P4-2 and P4-3 in parallel after it"*).

---

## Infrastructure Step 3: the auth wiring on protected routes

Phase 3 built `require_role` as a **class factory**. Phase 4 is its first real use.

```mermaid
graph TD
    REQ["Request with<br/>Authorization: Bearer …"] --> DECODE["decode_access_token<br/>verify HS256 signature + expiry"]
    DECODE -->|"bad / expired"| E401["401"]
    DECODE -->|"valid"| LOAD["load Profile from DB<br/>by sub"]
    LOAD -->|"missing / inactive"| E401
    LOAD -->|"found"| RANK{"profile.role rank ≥<br/>required rank?"}
    RANK -->|"viewer on a write"| E403["403"]
    RANK -->|"ok"| PASS["inject into handler"]

    style E401 fill:#f8d7da,stroke:#dc3545
    style E403 fill:#f8d7da,stroke:#dc3545
    style PASS fill:#d4edda,stroke:#28a745
```

The wiring in a router is one line per route group:

```python
# Simplified view — backend/app/api/tickets.py (P4-2)
router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])

read_router  = APIRouter(dependencies=[Depends(require_role(Role.VIEWER))])
write_router = APIRouter(dependencies=[Depends(require_role(Role.AGENT))])
```

Read routes hang off `read_router`, writes off `write_router`. The role rule is stated
**once per router**, not once per function — so adding a route can't accidentally
forget the guard.

### The database connection

`require_role` needs the DB to load the profile, and every repository needs it too.
Both go through `backend/app/core/database.py`:

```mermaid
graph TD
    REQ["Request"] --> DEP["FastAPI dependency<br/>get_session()"]
    DEP --> FACT["async_session_factory"]
    FACT --> ENGINE["async engine<br/>created once (get_engine)"]
    ENGINE --> POOL["Connection pool"]
    POOL --> SQLITE[("SQLite file<br/>sqlite+aiosqlite")]
    POOL -.->|"production"| PG[("Postgres / Supabase<br/>asyncpg")]

    DEP --> REPO["Repository(session)"]

    style SQLITE fill:#d4edda,stroke:#28a745
    style PG stroke-dasharray: 5 5
```

**One engine for the whole process**, created lazily on first use. The session is
per-request and closed when the response leaves. This is the single most important
infrastructure fact for scaling: the engine holds the connection pool, so two API
replicas mean two pools, and the database sees two connections — not one shared,
contended socket.

SQLite and Postgres differ only by the `DATABASE_URL` string. The models use
`String(36)` for ids and `JSON` (never `JSONB`) precisely so the same engine code runs
against both (`CLAUDE.md` §6).

---

## Infrastructure Step 4: the middleware stack with routers attached

Phase 4 adds no middleware — it **uses** the Phase 3 stack. But the picture changes
now that real routes exist behind it.

```mermaid
graph TD
    IN["Inbound HTTP"] --> CORS["1. CORS<br/>browser pre-flight, X-Request-ID exposed"]
    CORS --> RID["2. RequestId<br/>resolve or mint X-Request-ID"]
    RID --> RL["3. RateLimit<br/>120/min per IP → 429"]
    RL --> AUD["4. Audit<br/>record POST/PUT/PATCH/DELETE"]
    AUD --> ROUTE["4b. Route dispatch<br/>/api/v1/tickets …"]
    ROUTE --> DEP["4c. require_role<br/>401 / 403"]
    DEP --> HANDLER["Handler → Service → Repository"]
    HANDLER --> OUT["Response"]
    OUT --> AUD2["Audit writes the log line<br/>after the response"]
    AUD2 --> FIN["Back to client"]

    style RL fill:#fff3cd,stroke:#d4a017
    style AUD fill:#fff3cd,stroke:#d4a017
    style DEP fill:#f8d7da,stroke:#dc3545
```

Order matters and is fixed (`CLAUDE.md` §Phase 3 exit: *CORS → RequestId → RateLimit
→ Audit*):

| Position | Why here |
|---|---|
| CORS first | A rejected pre-flight must not consume a rate-limit slot. |
| RequestId second | Everything after it can tag its logs with the id. |
| RateLimit third | Reject before doing any work — including a DB read. |
| Audit fourth | It must see the *final* status code, so it wraps the route. |
| Auth last | Only requests that passed the cheap gates reach the DB. |

Reversing rate-limit and auth would mean every flood request costs a database query
to authenticate. Reversing audit and route would mean the audit log recorded `200` for
a request that actually 404'd.

### fakeredis stays in the path

The rate limiter talks to `core/redis.py`, which returns `fakeredis.FakeRedis` when
`USE_FAKE_REDIS=true` or `REDIS_URL` is empty. In Phase 4 tests, that is always the
case — so the full middleware stack, including rate limiting, runs with **no Redis
process and no network** (`backend/tests/conftest.py` blocks external sockets for the
whole suite).

---

## Infrastructure Step 5: container topology (deployment view)

Phase 4 is where the app becomes three deployable pieces. `CLAUDE.md` §4 names the
topology; `deployment/` holds `aws/ azure/ gcp/ kubernetes/ docker/`.

```mermaid
graph TB
    subgraph Edge["Edge"]
        LB["Load balancer / CDN<br/>TLS termination"]
    end

    subgraph Frontend["Frontend container :3000"]
        NEXT["Next.js 15<br/>App Router<br/>server components"]
    end

    subgraph Backend["Backend container :8000"]
        API["FastAPI<br/>uvicorn workers"]
        GRAPH["LangGraph workflow<br/>(Phase 10)"]
    end

    subgraph Data["Data services"]
        PG[("Postgres / Supabase<br/>16 tables + RLS")]
        RD[("Redis<br/>rate limit + short-term memory")]
        QD[("Qdrant / in-memory<br/>knowledge vectors")]
    end

    LLM["LLM provider<br/>(fake in DEMO_MODE)"]

    LB --> NEXT
    LB --> API
    NEXT -->|"REST /api/v1<br/>Bearer JWT<br/>X-Request-ID"| API
    API --> PG
    API --> RD
    API --> QD
    GRAPH --> LLM
    API --> GRAPH

    style NEXT fill:#e7f3ff,stroke:#0d6efd
    style API fill:#e7f3ff,stroke:#0d6efd
    style LLM stroke-dasharray: 5 5
```

### Docker networking

Inside a compose network the three containers talk by **service name**, not IP:

```mermaid
graph LR
    subgraph Net["Docker network: clouddesk (bridge)"]
        subgraph FE["frontend"]
            N["next:3000"]
        end
        subgraph BE["backend"]
            B["api:8000"]
        end
        subgraph DS["data"]
            P["postgres:5432"]
            R["redis:6379"]
            Q["qdrant:6333"]
        end
    end

    N -->|"http://api:8000/api/v1"| B
    B -->|"postgres:5432"| P
    B -->|"redis:6379"| R
    B -->|"qdrant:6333"| Q

    style N fill:#e7f3ff,stroke:#0d6efd
    style B fill:#e7f3ff,stroke:#0d6efd
```

The rules that make this work:

| Rule | Why |
|---|---|
| Containers address each other by **service name** | Docker's DNS resolves it; IPs change on every restart. |
| Data services are **not published** to the host in production | Only the load balancer reaches frontend and backend. Postgres, Redis and Qdrant are on the internal network only. |
| `DATABASE_URL`, `REDIS_URL`, `QDRANT_URL` come from **environment**, never a config file baked into the image | The same image runs in dev, staging and prod; only the env differs. |
| The backend needs **no inbound port** except the one the load balancer targets | Nothing on the internet talks to Postgres. |

### The two URLs the frontend needs — and the build-time trap

`CLAUDE.md` §11 records a constraint worth repeating: *`NEXT_PUBLIC_*` values are
inlined at build time → the frontend image is rebuilt per environment.*

```mermaid
graph TD
    SRC["frontend/lib/api.ts<br/>NEXT_PUBLIC_API_URL"] --> BUILD["next build"]
    BUILD --> BUNDLE["static JS bundle<br/>URL baked in as a string literal"]
    BUNDLE --> IMG["frontend image"]

    ENV1[".env staging<br/>API_URL = https://staging-api…"] -.->|"must be set<br/>before build"| BUILD
    ENV2[".env prod<br/>API_URL = https://api…"] -.->|"must be set<br/>before build"| BUILD

    style BUNDLE fill:#fff3cd,stroke:#d4a017
```

The consequence: you **cannot** ship one frontend image and point it at different
backends by setting an env var at runtime. The URL is a literal in the JavaScript.
This is why `deployment/` has per-environment build steps and why a misconfigured
frontend fails at build time, loudly, rather than at 3 a.m.

### Where secrets live

| Secret | Who holds it | Never goes to |
|---|---|---|
| `JWT_SECRET` / `SUPABASE_JWT_SECRET` | Backend only | Browser, logs, images |
| Supabase **service-role** key | Backend only, server-side | Browser (it gets the anon key) |
| `LLM_API_KEY` | Backend only | Frontend, logs, memory notes (N7) |
| `REDIS_URL` with password | Backend only | Frontend |

The Phase 3 exit criterion — *"no service-role secret is returned to the client"* — is
an infrastructure rule enforced by this table, not just by code review.

---

## Infrastructure Step 6: offline mode (why the demo needs nothing)

Everything above is the production picture. The demo picture is deliberately smaller,
and it is a designed state, not a degraded one:

| Component | Production | `DEMO_MODE=true` |
|---|---|---|
| Database | Postgres / Supabase | SQLite file `data/support.db`, created at startup |
| Redis | Redis server | `fakeredis`, in-process |
| Vector store | Qdrant | In-memory |
| LLM | Anthropic / OpenAI | `fake` provider — deterministic, no key (F14) |
| Demo data | Migrations + real import | `seed_service.bootstrap_demo_data()` from `sample_data/*.json` |
| Auth | Supabase Auth | `POST /auth/demo-login` (only when `DEMO_MODE=true`) |

```mermaid
graph TD
    subgraph Prod["Production"]
        P1["Postgres"] --- P2["Redis"] --- P3["Qdrant"] --- P4["LLM API"]
    end

    subgraph Demo["DEMO_MODE"]
        D1["SQLite file"] --- D2["fakeredis"] --- D3["in-memory vectors"] --- D4["fake LLM"]
    end

    CODE["Same application code<br/>same repositories<br/>same routers"] --> Prod
    CODE --> Demo

    style CODE fill:#ffe6b3,stroke:#d4a017,stroke-width:3px
```

The switch is **configuration only** — `DATABASE_URL`, `USE_FAKE_REDIS`,
`VECTOR_STORE`, `LLM_PROVIDER`. No `if DEMO_MODE:` branch inside a router. That is why
the whole test suite (316 tests at the end of Phase 3) runs offline on a laptop with
no network, and why the recruiter's demo needs no cloud account.

---

## Complete infrastructure diagram (end of Phase 4)

Solid = built. Dashed = specified by P4-1, built in P4-2/P4-3 or later.

```mermaid
graph TD
    CLIENT["Browser / API client"]

    subgraph App["FastAPI app :8000"]
        MW["Middleware<br/>CORS → RequestId → RateLimit → Audit"]

        subgraph Routes["Routers under /api/v1"]
            AR["auth<br/>(built, P3-2)"]
            TK["tickets<br/>(P4-2)"]
            CU["customers<br/>(P4-3)"]
        end

        SEC["require_role<br/>(built, P3-1)"]
        SVC["ticket_service /<br/>customer_service"]
        REPO["TicketRepository<br/>CustomerRepository<br/>(built, P2-3)"]
    end

    DB[("SQLite / Postgres")]
    REDIS[("Redis / fakeredis")]

    CLIENT --> MW --> AR
    MW --> TK
    MW --> CU
    TK --> SEC
    CU --> SEC
    TK --> SVC --> REPO
    CU --> SVC
    REPO --> DB
    MW --> REDIS
    SEC --> DB

    style TK stroke-dasharray: 5 5
    style CU stroke-dasharray: 5 5
    style SVC stroke-dasharray: 5 5
```

### Component wiring summary

| Component | File | State | Wired to |
|---|---|---|---|
| Middleware stack | `middleware/` | Built (P3) | App |
| Auth router | `api/auth.py` | Built (P3-2) | `require_role`, `Profile` repo |
| Health routes | `main.py` | Built (P1-2) | `core/health.py` |
| Tickets router | `api/tickets.py` | **P4-2** | `require_role`, ticket service |
| Customers router | `api/customers.py` | **P4-3** | `require_role`, customer service |
| Ticket service | `services/ticket_service.py` | **P4-2** | Ticket + TicketMessage repos |
| Customer service | `services/customer_service.py` | **P4-3** | Customer, Subscription, Workspace, Memory repos |
| Repositories | `repositories/repositories.py` | Built (P2-3) | SQLAlchemy session |
| Session factory | `core/database.py` | Built (P2-1) | Engine → SQLite/Postgres |
| Redis client | `core/redis.py` | Built (P3-3) | Real Redis / fakeredis |

---

## What changes in Phase 5+

| Phase | Infrastructure addition |
|---|---|
| **5** | Qdrant (or in-memory) vector store joins the data tier; ingest path writes chunks |
| **6** | Tool registry and mock integrations — outbound calls to fake billing/CRM services |
| **8** | Redis becomes a real dependency for short-term memory, not just rate limiting |
| **10** | LangGraph checkpointer adds `data/checkpoints.db` (or a Postgres table) and a background-task executor |
| **12** | Next.js container joins; `NEXT_PUBLIC_API_URL` becomes a build-time input |
| **Deploy** | `deployment/` gains Dockerfiles, compose, and per-cloud manifests for AWS / Azure / GCP |