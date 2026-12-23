# Phase 13 — Infra Design Evolution

Phase 13 built the ticket workflow screen (frontend; the only backend
change was a one-function fix in `workflow_service._jsonable`, see below).
This document explains how the pieces are
wired at runtime: which process talks to which, over what port, with
what data, and how a click on the ticket screen travels through the
system. It is written so a reader with no Docker experience can follow
the request path.

## The big picture

There are two processes that matter in Phase 13:

1. **Next.js frontend** on port **3000** — renders the ticket screen.
2. **FastAPI backend** on port **8000** — owns the database, the graph,
   and every business rule.

The browser talks directly to both over HTTP. The frontend is *not* a
reverse proxy: it calls the backend itself, from the browser, using the
`NEXT_PUBLIC_API_URL` value baked in at build time. There is no Docker
network between them in the local demo — both run on the same machine,
and the browser reaches them by `localhost`.

```mermaid
flowchart LR
    Browser[Browser :3000] -->|HTML/JS| Next[Next.js frontend :3000]
    Browser -->|REST + Bearer JWT| API[FastAPI backend :8000]
    API -->|SQL| DB[(SQLite ./data/support.db)]
    API -->|checkpoints| CK[(SQLite ./data/checkpoints.db)]
```

## Why the frontend calls the backend directly

`NEXT_PUBLIC_API_URL` is read once, at build time, in `frontend/lib/api.ts`:

```ts
export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
```

That means the address is frozen into the JavaScript bundle when the
image is built. Changing it later requires a rebuild — this is the one
build-time value the Phase 12 exit criteria call out explicitly.

The alternative (a server-side proxy) would hide the backend address
behind the frontend, but it would also add latency and a second hop for
every poll. For a demo-grade, offline-first product the direct call is
the honest choice: the browser holds the token, the backend checks it,
and nothing pretends to be more than it is.

## The token travels with every request

After demo login, the browser stores two things in `localStorage`:

- `clouddesk_token` — the JWT access token,
- `clouddesk_user` — the profile (id, email, role).

Every API request attaches `Authorization: Bearer <token>` in
`request()` (`frontend/lib/api.ts`). The backend validates the token and
applies `require_role`:

| Role | Rank | Ticket screen |
|---|---|---|
| viewer | 1 | Read everything; all action buttons disabled |
| agent | 2 | Run, approve/reject, reply, request-info, escalate |
| admin | 3 | Agent rights, plus knowledge reindex elsewhere |

The UI hiding a button is *not* the security boundary. If a viewer
hand-crafts a request anyway, the backend returns `403
{"detail": "insufficient role"}`. The frontend only saves a pointless
round-trip.

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as Next.js :3000
    participant F as FastAPI :8000
    B->>N: GET /tickets/CD-1002
    N-->>B: HTML + JS bundle
    B->>F: GET /api/v1/tickets/CD-1002 (Bearer)
    F-->>B: TicketDetail JSON
    B->>F: GET /tickets/CD-1002/workflow (Bearer)
    F-->>B: WorkflowState JSON
    B->>F: GET /tickets/CD-1002/events (Bearer)
    F-->>B: {events: [...]}
```

## Polling: the screen is a 2-second metronome

The workflow runs in the backend, not in the browser. After `POST
/tickets/{id}/run` returns `202 {workflow_id, status: "queued"}`, the
screen polls:

- `GET /tickets/{id}/workflow` — the latest run state (`completed_nodes`,
  `current_node`, `approval_status`, `approval_request_id`, ...),
- `GET /tickets/{id}/events` — the audit trail of node/tool/LLM events.

Both use `usePolling` (`frontend/lib/hooks.ts`) with a 2 s interval. The
interval is a plain `setInterval`; there are no websockets, no server
push. This is deliberate:

- The backend writes state to the database after **every** node, so a
  poll always sees a consistent snapshot.
- A dropped connection keeps the last good value and shows a banner
  instead of blanking the page.
- The demo runs fully offline (`DEMO_MODE`, fake LLM provider), so
  polling keeps everything on the same local HTTP path.

```mermaid
flowchart TD
    Run[POST /run → 202 queued] --> Tick[setInterval 2000 ms]
    Tick --> W[GET /workflow]
    Tick --> E[GET /events]
    W -->|ok| Steps[deriveSteps → tick checklist]
    E -->|ok| Events[EventsPanel last 12]
    W -->|NetworkError| Keep[Keep last good data + banner]
    E -->|NetworkError| Keep
    Steps --> Done{status completed?}
    Done -->|yes| Stop[Screen settles]
    Done -->|waiting_for_approval| Decide[Approve / Reject appears]
```

## The approval interrupt: where the backend waits for a human

When the graph reaches `human_approval` and an action needs approval,
it calls `interrupt()` and pauses. The backend:

1. Writes an `approval_requests` row (`status = pending`).
2. Sets the ticket to `waiting_on_approval` and saves the graph state
   in the checkpoint store (`./data/checkpoints.db`).
3. Returns control — the API never blocks waiting for a human.

The frontend learns about the pause only through polling: the polled
`WorkflowState` carries `approval_status: "pending"` and
`approval_request_id`. The Approve/Reject panel renders from those
fields, so it appears the moment the poll sees the pause — no separate
"list pending approvals" call is needed on this screen.

The agent's decision goes to `POST /approvals/{id}/approve` or
`/reject`. That route records the decision and resumes the graph with
`Command(resume=...)` in a background task, returning `200
{"detail": "approved"}` immediately. The screen refreshes its polls and
the checklist advances again.

```mermaid
sequenceDiagram
    participant G as LangGraph
    participant API as FastAPI
    participant UI as Browser
    G->>API: human_approval interrupt()
    API->>API: approval_requests row (pending)
    API->>API: ticket → waiting_on_approval
    API-->>UI: (next 2 s poll) approval_status=pending, approval_request_id
    UI->>UI: Approve / Reject panel appears
    UI->>API: POST /approvals/{id}/approve
    API->>API: record decision, resume graph (background)
    API-->>UI: 200 {detail: approved}
    UI->>API: refresh polls → checklist advances
```

## Where data lives

| Store | Path | What it holds | Created by |
|---|---|---|---|
| Application database | `./data/support.db` | tickets, customers, workflow runs, events, approvals, escalations | `create_tables()` at startup; demo seed when empty |
| Checkpoint store | `./data/checkpoints.db` | LangGraph state per `thread_id` | `get_checkpointer()` on first run |
| Browser storage | `localStorage` | JWT + user profile only | login |
| Frontend build output | `frontend/.next/` | static + server bundles | `npm run build` |

Both database files are SQLite in the demo and live under `data/`,
which is git-ignored — a fresh clone regenerates them on first start.
No secrets are stored in either file, and the frontend bundle contains
no service-role key (it never talks to a database directly).

## Frontend build and run

```mermaid
flowchart TD
    Install[npm install] --> Build[npm run build]
    Build --> Routes[14 routes: /login, /dashboard, /tickets, /tickets/[id], ...]
    Routes --> Dev[npm run dev → :3000]
    Routes --> Prod[npm start → :3000]
    Build --> Docker[frontend/Dockerfile — Phase 14]
```

`npm run build` uses Next.js standalone output (`next.config.ts`), so
the production image needs only Node and the built bundle. Phase 13 did
not create Dockerfiles — those are Phase 14 (Evaluation and delivery).
The local verification used a portable Node 22 toolchain under `tools/`
(git-ignored), not a system install.

## What changed in Phase 13, infra-wise

Almost nothing — and that is the point. Phase 13 is the *join* phase:
the console shell (Phase 12) meets the approval workflow (Phases 10–11)
on one screen. The wiring above already existed; Phase 13 only made
the screen use all of it:

- `GET /events` envelope unwrapping fixed in the client
  (`{events: [...]}` → array), so the audit panel works against the
  real backend.
- Run/approve/reject/reply/request-info/escalate all go through the
  single `lib/api.ts` client — no second HTTP path.
- Polling cadence, error handling and role gating all reuse Phase 12
  infrastructure (`usePolling`, `role.ts`, `ui/*`).

One real backend fix was forced by the live probe: the paused run's
`approval_request_id` was discarded with the `__interrupt__` key in
`workflow_service._jsonable`. It is now lifted into the saved state
(`approval_status: "pending"` + ids) so the polling UI can render the
Approve/Reject panel. No ports, processes or stores changed.

## Verification

- `npm test` — 22 passed (includes new gating and endpoint-shape tests).
- `npm run build` — passes, 14 routes.
- Backend `pytest` — 901 passed (898 + 3 approval-gate regression tests).
- Browser check of the ticket page with the backend running.
