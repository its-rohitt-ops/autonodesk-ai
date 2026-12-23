# Phase 12 — Infrastructure Design Evolution

**Phase:** Console shell · **Tasks:** P12-1 → P12-4
**Scope:** Docker networking, component wiring and routing of the *frontend tier*.
Containers land in Phase 14 (Dockerfiles + compose); this phase fixes the *wiring
contract* they will implement: ports, env vars, build-time vs run-time config, and
the health probe chain.

---

## P12-1 · The two-process shape

The simplest wiring: two independent processes on two ports, talking over plain HTTP.
The browser only ever talks to the frontend origin; the frontend talks to the backend
origin when fetching data. Nothing is proxied yet.

```mermaid
flowchart LR
    Browser["Browser"]
    subgraph Frontend["frontend (Next.js) :3000"]
        Pages["App Router pages"]
    end
    subgraph Backend["backend (FastAPI) :8000"]
        API["/api/v1/*"]
        Health["/health · /health/live · /health/ready"]
    end
    Browser -->|HTTP :3000| Pages
    Pages -->|fetch NEXT_PUBLIC_API_URL| API
    classDef done fill:#d1fae5,stroke:#065f46
    class Browser,Pages,API,Health done
```

**Wiring decisions**

- `NEXT_PUBLIC_API_URL` is the single seam between tiers. Default
  `http://localhost:8000`; in Docker it becomes `http://backend:8000`.
- `next.config.ts` sets `output: "standalone"` so the Phase 14 image ships only the
  server bundle — no `node_modules` needed at runtime.

---

## P12-2 · Data path and the health probe chain

Every page goes through `lib/api.ts`; the frontend's own `/api/health` route
*proxies* the backend's `/health/live` so one probe proves both tiers. Server-side
fetches (route handlers) use the same `NEXT_PUBLIC_API_URL` — in Docker that is the
service name, not `localhost`.

```mermaid
sequenceDiagram
    actor Browser
    participant Next as Next.js :3000
    participant BE as FastAPI :8000
    Browser->>Next: GET /api/health
    Next->>BE: GET /health/live (no-store)
    BE-->>Next: 200 ok
    Next-->>Browser: { status: "ok", backend: "alive" }
    Browser->>Next: GET /tickets (page)
    Next-->>Browser: HTML (client component)
    Browser->>BE: fetch /api/v1/tickets (Bearer)
    BE-->>Browser: JSON
```

**Wiring decisions**

- Health proxy returns 503 `degraded` (with `backend: unreachable` / status) when the
  backend is down — the Phase 14 `HEALTHCHECK` can rely on it.
- Client components fetch directly from the browser (CORS is the backend's concern);
  route handlers fetch server-side. Both use the same base URL variable.

---

## P12-3 · Session wiring

The JWT lives in `localStorage` under `clouddesk_token`; the user record under
`clouddesk_user`. Every authenticated call attaches `Authorization: Bearer …`.
A 401 clears the session and redirects to `/login?reason=expired` — the browser's
only state, no cookies, no server session.

```mermaid
flowchart LR
    Login["POST /auth/demo-login"]
    LS["localStorage\nclouddesk_token · clouddesk_user"]
    Api["lib/api.ts request()\nAuthorization: Bearer"]
    BE["FastAPI require_role"]
    Login --> LS --> Api --> BE
    BE -.401.-> Exp["clearSession() →\n/login?reason=expired"]
    Exp --> Login
    classDef done fill:#d1fae5,stroke:#065f46
    class Login,LS,Api,BE done
```

**Security note:** `localStorage` tokens are readable by any JS on the origin.
Acceptable for a demo (DEMO_MODE, no real passwords, mock data); production would
move to `HttpOnly` cookies — noted here so the Phase 14 hardening pass does not miss it.

---

## P12-4 · Polling and degraded-mode wiring

Ticket detail polls `GET /tickets/{id}/workflow` and `.../events` every 2 s
(`usePolling`). A dropped connection keeps the last good payload and raises a
`NetworkError` banner; a server 4xx/5xx raises `ApiError` and shows the message.
No WebSocket, no server-sent events — polling keeps the wiring simple and the
backend stateless.

```mermaid
flowchart TD
    Detail["/tickets/[id]"]
    Poll["usePolling(2000ms)\nworkflow + events"]
    Ok["200 → render steps"]
    Net["NetworkError → banner\n(keep last good data)"]
    Err["ApiError → error state\nwith retry"]
    Detail --> Poll --> Ok
    Poll --> Net
    Poll --> Err
    classDef done fill:#d1fae5,stroke:#065f46
    class Detail,Poll,Ok,Net,Err done
```

---

## Final wiring (end of Phase 12) — ready for Phase 14 Docker

```mermaid
flowchart TD
    subgraph Host["Dev machine (today)"]
        FE["frontend :3000\nNEXT_PUBLIC_API_URL=http://localhost:8000"]
        BE["backend :8000\nDATABASE_URL=sqlite:///./data/support.db"]
        DB["SQLite ./data/support.db"]
        CK["checkpoints.db"]
    end
    subgraph Docker["Phase 14 (planned)"]
        FEn["frontend container\nNEXT_PUBLIC_API_URL=http://backend:8000"]
        BEn["backend container\nDATABASE_URL=postgres://…"]
        PG["postgres container"]
        RD["redis container"]
        Q["qdrant container"]
    end
    FE --> BE --> DB
    BE --> CK
    FEn --> BEn --> PG & RD & Q
    classDef done fill:#d1fae5,stroke:#065f46
    class FE,BE,DB,CK done
```

**Build-time vs run-time (important):** `NEXT_PUBLIC_*` values are *inlined at
`next build`*. Changing `NEXT_PUBLIC_API_URL` requires a rebuild — in Docker, a new
image. `frontend/.env.example` documents this; never put a service-role key in a
`NEXT_PUBLIC_*` variable.

**Routing summary**

| Route | Owner | Notes |
|---|---|---|
| `/`, `/login` | Next.js | Public |
| `/dashboard`, `/tickets*`, `/customers*`, `/knowledge`, `/escalations`, `/agents`, `/audit`, `/settings` | Next.js `(dashboard)` group | Client guard; backend still enforces roles |
| `/api/health` | Next.js route handler | Proxies backend `/health/live` |
| `/api/v1/*`, `/health*` | FastAPI :8000 | All data; JWT via Bearer |

**Verification:** `git status` shows only `frontend/` + `.gitignore` + `TASKS.md`
staged; the ignore rules (`node_modules/`, `.next/`, `next-env.d.ts`) were confirmed
by staging. The browser check and `npm run build` need Node, which is not installed
on this machine — run them on a Node-equipped host.
