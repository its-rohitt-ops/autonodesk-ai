# Phase 3 — System Design Evolution

> How the CloudDesk support platform's identity and request-guard design evolved
> from a simple starting point to the final architecture.

---

## Starting point (end of Phase 2)

At the end of Phase 2, we had a working backend with:
- A FastAPI app with health-check routes
- A database with 16 tables (tickets, customers, profiles, etc.)
- Repositories that can query the database
- No authentication, no rate limiting, no audit logging

**Problem:** Anyone can hit any route. There is no way to tell who a request
belongs to, no way to stop abuse, and no way to prove what happened.

---

## Design Step 1: JWT + Role-Based Access (P3-1)

### The simplest design that could work

We start with the most basic idea: **give each user a signed token that proves
who they are.**

```mermaid
graph LR
    subgraph "Simple JWT Design"
        U[User] -->|login| S[Server]
        S -->|creates token| T[JWT Token]
        T -->|sent with every request| S
        S -->|verifies signature| U
    end
```

### What we built

```python
# Simplified view of security.py
def create_access_token(user_id, email, role) -> str:
    """Create a signed JWT with user info and expiry."""
    payload = {"sub": user_id, "email": email, "role": role, "exp": ...}
    return jwt.encode(payload, SECRET, algorithm="HS256")

def require_role(minimum_role: Role):
    """Return a dependency that checks the token and enforces the role."""
    async def dependency(request: Request):
        token = extract_bearer(request)
        payload = decode_access_token(token)
        if role_rank(payload["role"]) < role_rank(minimum_role):
            raise HTTPException(403, "Forbidden")
        return load_profile_from_db(payload["sub"])
    return dependency
```

### Why this design?

- **Stateless:** The server doesn't store sessions. The token IS the session.
- **Tamper-proof:** If someone modifies the role in the token, the signature
  breaks and we reject it.
- **Composable:** `require_role(Role.AGENT)` works on any route — just attach
  it as a dependency.

### Subtask evolution

```mermaid
graph TD
    A[Token creation] --> B[Token verification]
    B --> C[Role comparison]
    C --> D[Profile loading from DB]
    D --> E[Request proceeds]
    
    A -.->|HS256 + secret| F[Core: security.py]
    C -.->|viewer=1, agent=2, admin=3| G[Rank system]
    E -.->|401 if inactive| H[Safety check]
```

---

## Design Step 2: Demo Auth Routes (P3-2)

### The problem

We need a way to test the system without a full login page. A "demo mode" that
hands out tokens for predefined users.

```mermaid
graph TD
    subgraph "Auth Routes Design"
        D[POST /auth/demo-login] -->|DEMO_MODE=true| T[Issue JWT]
        M[GET /auth/me] -->|Bearer token| P[Return profile]
        
        T -->|admin@clouddesk.demo| A[Admin token]
        T -->|sam.agent@clouddesk.demo| AG[Agent token]
        T -->|vic.viewer@clouddesk.demo| V[Viewer token]
    end
```

### Key decisions

1. **Three hard-coded profiles** from `sample_data/profiles.json` — no database
   lookup during login, just pick the right one by email or role.
2. **8-hour expiry** — long enough for a demo session, short enough to not be
   a security risk.
3. **`/me` route** uses the same `require_role(Role.VIEWER)` guard as every
   other protected route — proving the guard works end-to-end.

### Advanced consideration: production vs demo

```mermaid
graph LR
    subgraph "Production"
        SSO[SSO / OAuth] -->|real auth| T[Token]
    end
    subgraph "Demo"
        DL[demo-login] -->|no password| T
    end
    T -->|same format| API[Protected routes]
```

In production, the token would come from Supabase Auth or another identity
provider. In demo mode, we skip the password step. The rest of the system
doesn't care — it just verifies the token.

---

## Design Step 3: Rate Limiting (P3-3)

### The simplest design: fixed window per IP

```mermaid
graph TD
    subgraph "Rate Limiting Design"
        R[Request] --> IP[Get client IP]
        IP --> K[Build key: ratelimit:IP:MINUTE]
        K --> INCR[Increment counter in Redis]
        INCR --> CHECK{Counter > 120?}
        CHECK -->|No| PASS[Allow request]
        CHECK -->|Yes| BLOCK[Return 429]
    end
```

### Design decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Algorithm | Fixed window (per minute) | Simple, fast, sufficient for v1 |
| Key scope | Per IP address | No auth needed to rate-limit |
| Storage | Redis (or fakeredis) | Atomic INCR + EXPIRE, survives restarts |
| TTL | 120 seconds | 2x the window to prevent edge-case overflow |
| Limit | 120 requests/minute | Generous for real users, blocks scripts |

### Why not a sliding window or token bucket?

- **Fixed window** is the simplest to implement and reason about.
- It allows "burst" at the boundary (120 at :59, then 120 at :01) — acceptable
  for v1.
- We can upgrade to sliding window or token bucket later without changing the
  middleware interface.

### Subtask: Redis fallback

```mermaid
graph TD
    GC[get_redis] --> CHECK{USE_FAKE_REDIS or no REDIS_URL?}
    CHECK -->|yes| FR[fakeredis.FakeRedis]
    CHECK -->|no| RR[redis.Redis to real server]
    FR --> CACHE[cached as singleton]
    RR --> CACHE
```

The same code works offline (tests, demo) and online (production) because the
interface is identical.

---

## Design Step 4: Audit Middleware (P3-4)

### The simplest design: log state-changing requests

```mermaid
graph TD
    subgraph "Audit Middleware"
        REQ[Incoming request] --> METHOD{Is POST/PUT/PATCH/DELETE?}
        METHOD -->|No| SKIP[Skip — just pass through]
        METHOD -->|Yes| RECORD[Record: actor, action, resource, timing]
        RECORD --> PASS[Let request proceed]
        PASS --> DONE[Log the result after response]
    end
```

### What we log

| Field | Source |
|-------|--------|
| `actor_id` | JWT `sub` claim (decoded without verification — best effort) |
| `action` | HTTP method (POST, PUT, PATCH, DELETE) |
| `resource_type` | First path segment (e.g., "api") |
| `resource_id` | Second path segment (e.g., "v1") |
| `request_id` | From `X-Request-ID` header or UUID |
| `status_code` | Response status after handler runs |
| `duration_ms` | Time from request start to response complete |

### Why log only state changes?

- GET requests are idempotent and don't modify anything.
- Logging every read would create thousands of useless entries.
- POST/PUT/PATCH/DELETE always change something — those are the ones that
  matter for compliance and debugging.

### Middleware ordering

```mermaid
graph TD
    CORS[CORS Middleware] --> RID[Request ID Middleware]
    RID --> RL[Rate Limit Middleware]
    RL --> AUD[Audit Middleware]
    AUD --> APP[FastAPI App + Routes]
```

**Why this order?**
1. **CORS outermost** — handle preflight before anything else.
2. **Request ID** — every inner middleware needs the request ID for logging.
3. **Rate limit** — reject floods before spending time on audit/auth.
4. **Audit innermost** — closest to the route, so it can measure actual
   processing time and see the final status code.

---

## Final architecture (end of Phase 3)

```mermaid
graph TD
    subgraph "Request Pipeline"
        BROWSER[Browser/Frontend] -->|HTTPS + Bearer JWT| SERVER[FastAPI :8000]
        
        subgraph "Middleware Stack"
            CORS[CORS] --> RID[Request ID]
            RID --> RL[Rate Limit]
            RL --> AUD[Audit]
        end
        
        SERVER --> CORS
        AUD --> ROUTES[Routes]
        
        subgraph "Route Protection"
            ROUTES --> GUARD[require_role]
            GUARD -->|valid| HANDLER[Business Logic]
            GUARD -->|invalid| REJECT[401/403]
        end
        
        subgraph "External Dependencies"
            RL --> REDIS[Redis / fakeredis]
            GUARD --> DB[PostgreSQL / SQLite]
            AUD --> LOG[Structured JSON Logs]
        end
    end
```

### Key metrics

| Metric | Value |
|--------|-------|
| Middleware layers | 4 (CORS, RequestID, RateLimit, Audit) |
| JWT algorithm | HS256 |
| Token lifetime | 8 hours |
| Rate limit | 120 requests/minute per IP |
| Roles enforced | 3 (viewer, agent, admin) |
| Test coverage | 54 new tests (24 security + 13 auth + 7 rate limit + 10 audit) |

---

## What comes next (Phase 4+)

Phase 3 is the **security foundation**. Phase 4 will build the actual ticket and
customer APIs on top of it. Every new route will automatically get:
- Rate limiting (middleware handles it)
- Audit logging (middleware handles it)
- Role-based access (just add `Depends(require_role(...))`)

The security layer is now reusable infrastructure.