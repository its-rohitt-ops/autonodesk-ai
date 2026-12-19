# Phase 3 — Infrastructure Design Evolution

> How the infrastructure, Docker networking, and component wiring evolved
> during Phase 3 (Identity and Request Guards).

---

## Starting point (end of Phase 2)

At the end of Phase 2, the infrastructure was minimal:
- A single FastAPI process on port 8000
- SQLite for the database (no external DB server needed)
- No external services (no Redis, no vector store running)
- Everything runs in one process — no Docker, no networking

**Problem:** There was no way to control traffic flow, no way to count requests
from external services, and no shared state between requests.

---

## Infrastructure Step 1: Adding Redis (P3-3)

### What Redis does for us

Redis is an **in-memory key-value store**. We use it for rate-limiting counters.
It's fast (sub-millisecond reads/writes) and supports atomic operations —
critical for counting without race conditions.

```mermaid
graph TD
    subgraph "Before Phase 3"
        APP[FastAPI App] --> SQLITE[SQLite file]
    end
    
    subgraph "After P3-3"
        APP2[FastAPI App] --> SQLITE2[SQLite file]
        APP2 --> REDIS[Redis Server]
        REDIS -->|INCR + EXPIRE| COUNT[Rate limit counters]
    end
```

### Redis connection design

```python
# Simplified view of core/redis.py
def get_redis() -> Redis:
    """Return a cached Redis client."""
    if _redis_client is None:
        if settings.USE_FAKE_REDIS or not settings.REDIS_URL:
            _redis_client = fakeredis.FakeRedis()
        else:
            _redis_client = redis.Redis.from_url(settings.REDIS_URL)
    return _redis_client
```

### Docker networking for Redis (future production)

When we deploy with Docker Compose (Phase 13+), Redis will be a separate
container:

```mermaid
graph TD
    subgraph "Docker Compose Network"
        API[clouddesk-api :8000] -->|redis://redis:6379| REDIS_C[clouddesk-redis :6379]
        API -->|postgres://db:5432| DB_C[clouddesk-db :5432]
    end
    
    subgraph "Local Demo"
        API_LOCAL[FastAPI :8000] -->|fakeredis in-process| FR[fakeredis.FakeRedis]
        API_LOCAL -->|sqlite:///./data/app.db| SQLITE[SQLite file]
    end
```

**Key insight:** The application code is identical in both cases. The only
difference is the `REDIS_URL` environment variable:
- **Local/demo:** `USE_FAKE_REDIS=true` → no network, no container needed.
- **Production:** `REDIS_URL=redis://redis:6379` → connects to the Redis container.

---

## Infrastructure Step 2: Middleware Stack Wiring (P3-4)

### How middleware connects in FastAPI

FastAPI uses **ASGI middleware** — functions that wrap the entire app. Each
middleware can inspect/modify the request before it reaches the route, and
the response after the route finishes.

```mermaid
graph TD
    subgraph "ASGI Middleware Stack"
        EXT[External Request] --> CORS_M[CORSMiddleware]
        CORS_M --> RID_M[RequestIdMiddleware]
        RID_M --> RL_M[RateLimitMiddleware]
        RL_M --> AUD_M[AuditMiddleware]
        AUD_M --> ROUTER[FastAPI Router]
        
        ROUTER --> DEP[Dependencies: require_role]
        DEP --> HANDLER[Route Handler]
        
        HANDLER -->|response| AUD_M
        AUD_M -->|response| RL_M
        RL_M -->|response| RID_M
        RID_M -->|response| CORS_M
        CORS_M -->|response| EXT
    end
```

### Wiring in `main.py`

```python
# Simplified view of main.py middleware wiring
from starlette.middleware.cors import CORSMiddleware

app = FastAPI()

# Middleware is added in reverse order (last added = outermost)
app.add_middleware(AuditMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(RequestIdMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    ...
)
```

**Why reverse order?** In Starlette/FastAPI, the last middleware added is the
outermost one. So CORS (added last) is the first to see incoming requests.

---

## Infrastructure Step 3: Database Connection for Auth (P3-1)

### How `require_role` reaches the database

The `require_role` dependency needs to load the user's profile from the
database. It uses the same async session factory that routes use:

```mermaid
graph TD
    subgraph "Auth Dependency Chain"
        REQ[Incoming Request] --> GUARD[require_role dependency]
        GUARD -->|decode JWT| TOKEN[Token payload: sub, role]
        GUARD -->|role check| RANK{viewer < agent < admin?}
        RANK -->|yes| SESSION[Get AsyncSession]
        SESSION --> DB[Query Profile table]
        DB -->|found + active| PASS[Request proceeds]
        RANK -->|no| FORBID[403 Forbidden]
        DB -->|not found| UNAUTH[401 Unauthorized]
    end
```

### Session factory design

```python
# Simplified view — how the session is created
from backend.app.core.database import get_session_factory

async def _load_profile(session_factory, profile_id: str):
    async with session_factory() as session:
        result = await session.execute(
            select(Profile).where(Profile.id == profile_id)
        )
        return result.scalar_one_or_none()
```

The session is created **inside** the dependency — it's scoped to the request
and closed automatically when the `async with` block exits.

---

## Infrastructure Step 4: Logging Infrastructure (P3-4)

### How audit logs flow

```mermaid
graph TD
    subgraph "Audit Log Flow"
        MW[AuditMiddleware] -->|after response| BUILD[Build audit record]
        BUILD -->|logger: audit| JSON[JSON formatter]
        JSON --> STDOUT[stdout / log aggregator]
        
        subgraph "Log Record Fields"
            F1[actor_id: from JWT]
            F2[action: HTTP method]
            F3[resource: path segments]
            F4[request_id: from middleware]
            F5[status_code: response]
            F6[duration_ms: measured]
        end
        
        BUILD --> F1
        BUILD --> F2
        BUILD --> F3
        BUILD --> F4
        BUILD --> F5
        BUILD --> F6
    end
```

### Why structured JSON logs?

- **Machine-parseable:** Log aggregators (Datadog, CloudWatch, ELK) can index
  each field separately.
- **Searchable:** "Find all requests by user X that returned 500" is one query.
- **Future-proof:** When we persist audit logs to the database (Phase 4+), the
  same fields map directly to the `audit_logs` table columns.

---

## Complete infrastructure diagram (end of Phase 3)

```mermaid
graph TD
    subgraph "Client Layer"
        BROWSER[Browser / Frontend]
    end
    
    subgraph "Application Layer :8000"
        subgraph "Middleware Stack"
            CORS[CORS Middleware]
            RID[Request ID Middleware]
            RL[Rate Limit Middleware]
            AUD[Audit Middleware]
        end
        
        subgraph "Route Layer"
            AUTH_R[Auth Routes: /auth/demo-login, /auth/me]
            HEALTH[Health Routes: /health, /health/live, /health/ready]
        end
        
        subgraph "Security Layer"
            JWT[JWT decode + verify]
            RBAC[Role rank comparison]
        end
    end
    
    subgraph "Data Layer"
        SQLITE[(SQLite / PostgreSQL)]
        REDIS[(Redis / fakeredis)]
        LOGS[Structured JSON Logs]
    end
    
    BROWSER -->|HTTPS| CORS
    CORS --> RID --> RL --> AUD
    AUD --> AUTH_R
    AUD --> HEALTH
    AUTH_R --> JWT --> RBAC
    RBAC --> SQLITE
    RL --> REDIS
    AUD --> LOGS
```

---

## Component wiring summary

| Component | File | Depends on |
|-----------|------|-----------|
| `create_access_token` | `core/security.py` | `PyJWT`, `config.py` (secret) |
| `require_role` | `core/security.py` | `security.py` (decode), `database.py` (session) |
| `RateLimitMiddleware` | `middleware/rate_limit.py` | `core/redis.py` (client) |
| `get_redis` | `core/redis.py` | `config.py` (settings), `fakeredis` or `redis` |
| `AuditMiddleware` | `middleware/audit.py` | `middleware/request_id.py` (header), `logging` |
| `auth_router` | `api/auth.py` | `core/security.py`, `schemas/` |
| `main.py` wiring | `main.py` | All middleware + routers |

---

## What changes in Phase 4+

| Current (Phase 3) | Future (Phase 4+) |
|-------------------|-------------------|
| Audit → JSON logs to stdout | Audit → `audit_logs` table in database |
| fakeredis for rate limits | Real Redis container in Docker Compose |
| SQLite for profile lookups | PostgreSQL in production |
| No Docker networking | Docker Compose with service discovery |
| Single process | Multiple workers behind a load balancer |

The middleware and security code is **infrastructure-agnostic** — it doesn't
care whether it's running in a container, on a VM, or on a laptop. The only
thing that changes is the connection strings in environment variables.