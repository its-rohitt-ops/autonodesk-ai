# Phase 13 — Project System Design Evolution

Phase 13 (TASKS.md) built the **ticket workflow screen** — the one screen
that joins the Phase 12 console shell to the Phase 10/11 graph and
approval workflow. Almost no backend code changed: every control
calls an endpoint that already existed. The one exception is a fix the
live probe forced — see P13-4. The evolution below is therefore about
*presentation and interaction design*: from a read-only page, through a
live workflow panel, to a fully actionable, role-gated work surface.

---

## P13-1 · Ticket detail layout — one page becomes a layout

### Beginning (P12-4 baseline)

The ticket page was a single component file doing everything: fetching,
rendering the header, the customer card, the conversation, the events
and the usage panel inline. It was read-only.

```mermaid
flowchart TD
    Page[page.tsx — fetch + render all] --> Api[lib/api.ts]
    Page --> Steps[WorkflowSteps]
    Page --> Pills[ui/pill]
    Page --> States[ui/states]
```

### End of P13-1

The presentation is extracted into pure components that render only what
they are given (`frontend/components/tickets/ticketDetailLayout.tsx`):
`TicketHeader`, `CustomerMessageCard`, `CustomerPanel`, `MessageThread`,
`EventsPanel`, `UsagePanel`. The page keeps only data hooks and
composition. The layout is now reusable and testable without fetching.

```mermaid
flowchart TD
    Page[page.tsx — hooks + composition] --> H[TicketHeader]
    Page --> M[CustomerMessageCard]
    Page --> W[WorkflowSteps + WorkflowDetails]
    Page --> T[MessageThread]
    Page --> C[CustomerPanel]
    Page --> E[EventsPanel]
    Page --> U[UsagePanel]
    H --> Pills[ui/pill]
    M --> Card[ui/card]
    T --> Card
    C --> Card
    E --> Card
    U --> Card
```

**Design decision:** layout components take data as props and never fetch.
This keeps the page thin and lets P13-2/P13-3 add behaviour without
rewriting markup.

---

## P13-2 · Workflow steps and polling — from static snapshot to live trace

### Beginning

The workflow panel showed the 12 steps, but the page polled only the
ticket detail once. The workflow state and events were fetched, but the
steps panel had no findings detail and `getEvents` had a latent bug:
the client typed the response as a bare array while the backend returns
`{events: [...]}` (verified in `backend/app/api/tickets.py`
`_workflow_events_sync`).

### End of P13-2

- `getEvents` unwraps the envelope and returns `WorkflowEvent[]`.
- `WorkflowDetails` (`components/workflow/workflowDetails.tsx`) renders
  classification, severity reason, retrieved evidence, diagnosis,
  resolution plan (including the proposed customer reply, shown for
  review only), planned actions and the ticket summary — filling in as
  the steps complete.
- Two pure gating helpers were added to `lib/workflowSteps.ts`:
  `isWorkflowBusy` (queued/running/waiting_for_approval) and
  `canRunWorkflow` (open ticket + idle workflow), mirroring the backend's
  409 conflict rules in `ticket_service.start_run`.

```mermaid
sequenceDiagram
    participant UI as Ticket page
    participant API as FastAPI
    participant DB as SQLite/Postgres
    UI->>API: POST /tickets/{id}/run (202)
    API-->>UI: {workflow_id, status: queued}
    loop every 2 s
        UI->>API: GET /tickets/{id}/workflow
        API->>DB: latest WorkflowRun state
        API-->>UI: WorkflowState (completed_nodes, current_node, ...)
        UI->>UI: deriveSteps() → tick checklist
        UI->>API: GET /tickets/{id}/events
        API-->>UI: {events: [...]}
        UI->>UI: EventsPanel shows last 12
    end
```

**Design decision:** polling, not websockets. The backend already saves
state after every node and the contract specifies 2 s polling; polling
keeps the demo offline-safe and the UI simple. `usePolling` keeps the
last good value on `NetworkError`, so a dropped connection shows a
banner instead of a blank page.

---

## P13-3 · Approve, reject, reply, and escalate — the human half of F12

### Beginning

No action controls existed. The demo checkpoint (PLAN_PHASE Phase 12)
required: run, watch 12 steps poll, approve, send reply — and confirm a
viewer sees everything disabled.

### End of P13-3

`frontend/components/tickets/ticketActions.tsx` owns all five actions:

| Action | Endpoint | Gate |
|---|---|---|
| Run AI workflow | `POST /tickets/{id}/run` | agent+; disabled while busy or resolved/closed |
| Approve / Reject | `POST /approvals/{id}/approve` / `/reject` | agent+; rendered only while `approval_status === "pending"`, using `approval_request_id` from polled state |
| Reply | `POST /tickets/{id}/reply` | agent+; non-blank body; optional internal flag |
| Request information | `POST /tickets/{id}/request-info` | agent+; 1–10 questions, one per line |
| Escalate | `POST /tickets/{id}/escalate` | agent+; non-blank reason; normal/urgent priority |

Every form validates locally against the service-layer rules before
sending, shows its own busy/error state, and on success the page
refreshes ticket, workflow and events. Viewers see all controls
disabled with a title explaining why; the backend still returns 403 if
a request slips through (`require_role`).

```mermaid
flowchart TD
    Run[Run AI workflow] --> Poll[Poll workflow + events every 2 s]
    Poll --> Steps[12-step checklist ticks]
    Steps --> Pause[human_approval pauses: status = waiting_for_approval]
    Pause --> Decide{Agent decision}
    Decide -->|Approve| Resume[Resume graph → execute → summary → memory]
    Decide -->|Reject| Esc[Graph routes to escalation]
    Resume --> Reply[Agent edits + sends final reply]
    Reply --> End[Ticket resolved / closed]
```

```mermaid
flowchart LR
    Viewer[viewer] -->|sees| Disabled[All controls disabled]
    Agent[agent] -->|can| Run
    Agent -->|can| Approve
    Agent -->|can| Reply
    Agent -->|can| Escalate
    Admin[admin] -->|can| Everything
    Run --> Backend403[Backend require_role still enforces]
    Approve --> Backend403
    Reply --> Backend403
    Escalate --> Backend403
```

**Design decision:** the approval decision reads `approval_request_id`
from the polled `WorkflowState`, not from a separate approvals fetch.
The workflow state is already polling every 2 s, so the Approve/Reject
panel appears the moment the graph pauses — no extra request, no race.

---

## P13-4 · Frontend unit tests — pure logic first

### Beginning

14 tests covered formatting, role ladder, step derivation and basic API
client behaviour.

### End of P13-4

22 tests:

- `workflowSteps.test.ts` — new: `isWorkflowBusy` and `canRunWorkflow`
  (the two Run-button decisions).
- `api.test.ts` — new: the `{events}` envelope unwrap, run/approve/
  reject/reject sub-route URLs and bodies, reply body + internal flag,
  request-info and escalate bodies.

No DOM testing library was added: the project deliberately keeps the
test environment Node-only, so all new tests target pure functions and
the fetch client. The interactive behaviour is verified by the
production build and the browser pass.

```mermaid
flowchart TD
    Pure[Pure helpers: deriveSteps, canRunWorkflow, isWorkflowBusy] --> Tests[__tests__/workflowSteps.test.ts]
    Client[api client: getEvents unwrap, run/decide/reply/escalate] --> ApiTests[__tests__/api.test.ts]
    UI[TicketActions / layout] --> Build[next build type-checks]
    UI --> Browser[check_app browser pass]
```

---

## End state of the phase

```mermaid
flowchart TD
    subgraph Browser
        Page[page.tsx — hooks + refreshAll]
        Layout[ticketDetailLayout: header, message, thread, panels]
        Steps[workflowSteps + workflowDetails]
        Actions[ticketActions: run / approve / reject / reply / info / escalate]
        Lib[lib/api, lib/hooks, lib/workflowSteps, lib/role]
    end
    subgraph Backend
        Tickets[/api/v1/tickets]
        Approvals[/api/v1/approvals]
        Graph[LangGraph workflow]
    end
    Page --> Layout
    Page --> Steps
    Page --> Actions
    Actions --> Lib
    Lib --> Tickets
    Lib --> Approvals
    Tickets --> Graph
    Approvals --> Graph
```

**Verified:** `npm test` 22 passed; `npm run build` passes (14 routes);
backend `pytest` 901 passed (898 + 3 approval-gate regression tests).
`.gitignore` needed no change: `.next/`, `node_modules/`, `tools/`,
`data/` were already covered.

## Live-probe fix · the approval gate was invisible to the UI

The first end-to-end probe (agent login, `POST /run` on CD-1002, poll
`GET /workflow`) paused correctly — `status: waiting_on_approval`, 7
nodes — but the state kept `approval_status: "not_required"` and no
`approval_request_id`. The Approve/Reject panel reads exactly those
fields, so it could never appear.

Root cause: `human_approval` interrupts with
`{"approval_request_ids": [...]}`, but `_jsonable` in
`backend/app/services/workflow_service.py` stripped the `__interrupt__`
key when saving the run — discarding the only copy of the ids.

Fix: `_jsonable` now calls `_interrupt_approval_payload` and publishes
`approval_status: "pending"`, `approval_request_id` (first id) and
`approval_request_ids` into the saved state. `build_workflow_state`
keeps its `not_required` default for runs that never pause, and a
resumed run overwrites the fields with the completed state. The probe
re-verified: `approval: pending <id>`, approve → 200, 30 events.
