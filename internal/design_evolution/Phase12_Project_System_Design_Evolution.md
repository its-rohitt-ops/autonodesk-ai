# Phase 12 — Project System Design Evolution

**Phase:** Console shell (Next.js frontend) · **Tasks:** P12-1 → P12-4
**Depends on:** P4-1 (API contract), P3-2 (demo auth) · **Unblocks:** Phase 13 (ticket workflow screen)

This document traces the frontend from its first sketch — a static page shell — to the
role-aware, typed, live-polling console built at the end of Phase 12. Each subtask gets
a diagram; the "evolution" is the growing discipline between layers: *one nav list, one
API client, one role ladder, one shared UI kit*.

---

## P12-1 · Next.js app shell and navigation — the frame

The simplest useful design: a root layout, a `(dashboard)` route group with sidebar +
header, a home page, a login page, and a hand-written UI kit (no UI library). Pages are
skeletons; no data yet.

```mermaid
flowchart TD
    subgraph Browser["Next.js 15 App Router"]
        Root["app/layout.tsx\n(metadata + globals)"]
        Home["app/page.tsx\n(home)"]
        Login["app/login/page.tsx"]
        Group["app/(dashboard)/layout.tsx\n(route group: chrome only)"]
        Shell["DashboardShell\n(Sidebar + TopHeader + main)"]
        Side["components/layout/sidebar.tsx\n(nav.ts: single source)"]
        Pages["dashboard / tickets / customers /\nknowledge / escalations / agents /\naudit / settings (skeletons)"]
    end
    Root --> Home
    Root --> Login
    Root --> Group
    Group --> Shell
    Shell --> Side
    Shell --> Pages
    classDef done fill:#d1fae5,stroke:#065f46
    class Root,Home,Login,Group,Shell,Side,Pages done
```

**Design decisions**

- Route group `(dashboard)` — the URL stays clean (`/tickets`) while the layout adds
  chrome. The root layout is shared by public pages too.
- `nav.ts` is the *only* place hrefs live; the sidebar renders from it (no duplication).
- UI kit is hand-written (`components/ui/*`): button, card, pills, states — plain
  Tailwind, no dependency, no gradients (CLAUDE.md §11).

---

## P12-2 · Typed API client — the translator

Screens stop knowing HTTP. A single client (`lib/api.ts`) owns `fetch`, the Bearer
token, 401 → `/login?reason=expired`, and `NetworkError` vs `ApiError`. Types
(`lib/types.ts`) mirror the real backend schemas — `schemas/{common,ticket}.py` and
`services/{ticket,customer}.py` — not just the contract doc (ticket summaries have no
`approval_status` yet; the types say so honestly).

```mermaid
flowchart LR
    subgraph Frontend["frontend/"]
        Pages["Pages / components"]
        Hooks["lib/hooks.ts\nuseFetch · usePolling"]
        Api["lib/api.ts\napi.* methods"]
        Types["lib/types.ts\nwire shapes"]
        Fmt["lib/format.ts · lib/cn.ts"]
    end
    subgraph Backend["FastAPI :8000"]
        Routers["auth · tickets · customers\nknowledge · approvals"]
    end
    Pages --> Hooks --> Api --> Routers
    Api -.-> Types
    Pages -.-> Fmt
    classDef done fill:#d1fae5,stroke:#065f46
    class Pages,Hooks,Api,Types,Fmt done
```

**Design decisions**

- `NetworkError` (fetch threw) keeps last-good data + banner; `ApiError` (server said
  no) surfaces the message. Hooks split the two.
- `usePolling` (2 s default) is the ticket screen's live engine; `useFetch` is one-shot
  for list pages.
- Contract-only methods (`dashboardSummary`, `agentsOverview`, `auditLogs`,
  `settings`) are typed and present, but their callers degrade to an honest
  `EndpointPendingState` on 404 until the P13 backend backfill.

---

## P12-3 · Login and role-aware layout — who may act

Demo sign-in (`POST /api/v1/auth/demo-login`) → JWT stored in `localStorage` →
`DashboardShell` client-side guard (logged-out browsers redirect). The role ladder
`viewer 1 < agent 2 < admin 3` mirrors `require_role` in the backend; `lib/role.ts`
(`hasRole`, `canAct`, `isAdmin`) gates affordances only — the backend still enforces 403.

```mermaid
sequenceDiagram
    actor User
    participant Login as /login
    participant Api as api.demoLogin
    participant Backend as FastAPI /auth/demo-login
    participant Shell as DashboardShell
    User->>Login: pick demo profile
    Login->>Api: demoLogin({ email })
    Api->>Backend: POST (no token)
    Backend-->>Api: { access_token, user }
    Api->>Login: saveSession(token, user)
    Login->>Shell: router.push("/dashboard")
    Shell->>Shell: storedUser()? no → /login
    Shell->>Shell: canAct(user) gates buttons
```

**Design decisions**

- No passwords in v1 (DEMO_MODE) — matches the backend's demo profiles exactly.
- The guard is *client-side politeness*: real protection stays in `require_role`.
- Duplicated `canAct` helpers in `lib/api.ts` and `lib/role.ts` were consolidated into
  `lib/role.ts` as the single source; `api.ts` keeps only session storage.

---

## P12-4 · Read-only list pages — live data, no actions yet

Each shipped router gets a page; contract-only routes get typed pages with honest
empty states. Ticket detail polls `workflow` + `events` every 2 s and renders the
12-step panel derived purely from `WorkflowState` (`lib/workflowSteps.ts`, mirrors
`GRAPH_NODES`).

```mermaid
flowchart TD
    subgraph Live["Live (router exists)"]
        T["/tickets · /tickets/[id]\nGET tickets, workflow, events"]
        C["/customers · /customers/[id]\nGET customers"]
        K["/knowledge\nPOST knowledge/search"]
        D["/dashboard\nGET tickets + approvals + health"]
        E["/escalations\npending approvals (live)"]
    end
    subgraph Pending["Typed, waiting on backend (P13)"]
        A["/agents · GET /agents"]
        Au["/audit · GET /audit"]
        S["/settings · GET /settings"]
    end
    T & C & K & D & E --> Client["lib/api.ts"]
    A & Au & S --> PendingState["EndpointPendingState\n(honest, no fake data)"]
```

**Design decisions**

- Read-only by design: action buttons are disabled (Phase 13 adds run/approve/reply).
- Ticket detail keeps last-good data on network loss (`usePolling` + `NetworkBanner`).
- Workflow step derivation is pure and unit-tested — the component only renders marks.

---

## Final design (end of Phase 12)

```mermaid
flowchart TD
    Browser["Browser (:3000)"]
    Next["Next.js 15 — App Router\nlayout · (dashboard) group · /login"]
    Kit["UI kit: button · card · pills · states"]
    Lib["lib/: types · api · hooks · role\nformat · cn · workflowSteps"]
    API["FastAPI (:8000)\n/api/v1/* + /health"]
    subgraph NotYet["Waiting on P13 backend backfill"]
        M["/dashboard/summary · /escalations\n/agents · /audit · /settings"]
    end
    Browser --> Next --> Kit & Lib
    Lib --> API
    API -.-> M
    classDef done fill:#d1fae5,stroke:#065f46
    class Browser,Next,Kit,Lib,API done
```

**What changed across the phase**

| Before (start) | After (end of Phase 12) |
|---|---|
| No frontend at all | Full shell: 11 routes, nav from one list |
| Screens would hand-roll `fetch` | One typed client, one error taxonomy |
| Roles were backend-only | Role-aware UI (politeness) + backend 403 (truth) |
| Static pages | 2 s polling on ticket detail, network-loss banner |
| Fake data temptation | `EndpointPendingState` — honest gaps, typed pages |

**Verification:** backend regression 898 passed; frontend Vitest suite (format,
workflowSteps, role, api client) written — run with `cd frontend && npm test`
(Node is not installed on the dev machine, so the suite was not executed here).
