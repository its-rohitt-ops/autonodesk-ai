# Phase 13 — Interview Questions & Answers

Ticket workflow screen (F12). Each answer is grounded in the code as
built in Phase 13: `frontend/app/(dashboard)/tickets/[id]/page.tsx`,
`frontend/components/tickets/`, `frontend/components/workflow/`,
`frontend/lib/{api,hooks,workflowSteps,role}.ts`, and the backend
endpoints they call.

---

## The screen itself

**Q1. What did Phase 13 actually build?**
A. The ticket detail screen turned from read-only into the working
desk: header with status/severity/category pills, customer message,
12-step workflow panel, findings (classification, evidence, diagnosis,
resolution plan), conversation thread, customer panel, events and usage
panels, plus five actions — run, approve/reject, reply, request-info,
escalate. The layout lives in `ticketDetailLayout.tsx`; the page only
fetches and composes.

**Q2. Why split the page into layout, workflow and actions components?**
A. So each part has one job and can be read (and reused) alone. The
layout components are pure presentation — they take data as props and
never fetch. The page owns the hooks. Actions own their own form state.
If the layout needs to change, nobody touches the fetching logic.

**Q3. How does the agent watch the workflow run?**
A. Polling. `POST /tickets/{id}/run` returns `202` immediately with
`{workflow_id, status: "queued"}`. The page then re-fetches
`GET /tickets/{id}/workflow` and `GET /tickets/{id}/events` every
2 seconds via `usePolling`. `deriveSteps()` turns `completed_nodes` /
`current_node` into done/active/waiting/pending, and the checklist
ticks forward.

**Q4. Why polling and not websockets?**
A. The backend saves workflow state after every node, so a poll always
sees a consistent snapshot. Polling is simpler, works in the offline
demo, and matches the contract (2 s). A dropped connection keeps the
last good value and shows a banner instead of blanking the page —
acceptable for a support console; not a real-time chat.

**Q5. What does the screen show while the graph is paused on approval?**
A. The `human_approval` step shows "waiting for approval" (⏸), the
workflow status reads `waiting_for_approval`, and the Approve/Reject
panel appears. It renders from the polled `WorkflowState` fields
`approval_status === "pending"` and `approval_request_id` — no extra
request needed.

---

## Actions and the approval gate

**Q6. Walk me through approving a refund.**
A. The workflow pauses at `human_approval` with an `approval_requests`
row in `pending` state. The agent reads the resolution plan (the draft
refund action, marked "needs approval") and clicks Approve with an
optional note. `POST /approvals/{id}/approve` records the decision and
resumes the graph in a background task, returning `200 {"detail":
"approved"}`. The screen refreshes its polls and the checklist resumes.

**Q7. What happens on Reject?**
A. Same route family, `/reject`. The graph resumes with a negative
decision and routes to `escalation`, so a human team handles the
ticket instead of the AI proceeding.

**Q8. Why can't the AI just refund on its own?**
A. Tool policy (F9): consequential actions — anything that costs money
or touches an account — require human approval. The `human_approval`
node calls `interrupt()`; the decision is a human's, recorded with
who decided and why. Automation prepares; a person authorises.

**Q9. Where is the role check enforced — the UI or the backend?**
A. Both, but the backend is the boundary. The UI disables controls for
viewers (and hides Approve/Reject unless pending), which is politeness.
`require_role` on the router still returns `403 {"detail":
"insufficient role"}` if a request slips through. Never trust the
frontend for authorisation.

**Q10. How does the Run button know not to double-run?**
A. `canRunWorkflow()` in `workflowSteps.ts`: Run is offered only for an
open ticket (not resolved/closed) whose workflow is idle. `queued`,
`running` and `waiting_for_approval` are "busy" — the backend would
answer 409 for a second run anyway. The button disables pre-emptively
so the agent never sees a 409.

**Q11. What does Reply do, and what about the AI's draft?**
A. The AI's proposed reply is shown in the Findings panel for review
only. The agent writes (or edits) the final text in the Reply form and
presses Send — `POST /tickets/{id}/reply` stores it as an agent message
and does **not** run the workflow. A checkbox marks it as an internal
note instead of a customer-visible reply.

**Q12. How does Request information work?**
A. One question per line, 1–10 (validated locally, matching the service
rules). `POST /tickets/{id}/request-info` writes one numbered,
customer-visible message and sets the ticket to `waiting_on_customer`
in the same transaction, so the queue stops chasing it.

**Q13. Escalation — manual vs AI?**
A. The screen's Escalate form is a human action: reason + normal/urgent
priority → `POST /tickets/{id}/escalate`, team `support-escalations`,
ticket status `escalated`. AI-triggered escalations are written by the
workflow itself, never by a client. The route marks `created_by:
"human"`.

---

## Data shapes and a bug Phase 13 fixed

**Q14. What was wrong with the events panel before Phase 13?**
A. `getEvents` was typed as returning a bare `WorkflowEvent[]`, but
the backend returns `{events: [...]}`. The page iterated over the
envelope object, so the audit trail would break against the real
backend. Phase 13 unwraps the envelope in `lib/api.ts` and added a
test asserting the shape.

**Q14b. A live check found a second, deeper bug. What was it?**
A. Running CD-1002 against the real backend paused correctly at
`human_approval`, but the polled workflow state never carried
`approval_status: "pending"` or `approval_request_id` — so the
Approve/Reject panel could never appear. The ids existed only inside
the LangGraph `__interrupt__` payload, which `_jsonable` stripped when
saving the run. Phase 13 fixed `_jsonable` to lift the payload into
plain `approval_status` / `approval_request_id` /
`approval_request_ids` fields, with three regression tests. The live
probe now sees `approval: pending <id>` and approve returns 200.

**Q15. Where do the frontend types come from?**
A. They mirror the backend services/schemas, not just the contract
document — e.g. `TicketDetail` includes `resolution_actions`,
`escalation` and `incident`; `WorkflowState` mirrors
`build_workflow_state`. When the backend shape changes, the type and
its tests change with it.

**Q16. What happens after an action succeeds?**
A. The page calls `refreshAll()` — re-fetching the ticket detail, the
workflow state and the events — so the screen never shows a stale
picture after a Run, a decision, a reply, or an escalation.

---

## Testing and verification

**Q17. What tests cover Phase 13?**
A. 22 frontend tests (Vitest, Node environment, no DOM). New in Phase
13: `isWorkflowBusy` / `canRunWorkflow` gating, and API client tests
for the events envelope unwrap, run/approve/reject sub-routes and
bodies, reply body + internal flag, request-info and escalate bodies.
`npm run build` type-checks the components. The backend suite is 901
tests — 898 before Phase 13, plus the three approval-gate regression
tests added when the live probe found the missing gate fields.

**Q18. Why no component/DOM tests?**
A. The project keeps the test environment Node-only and deliberately
tests pure logic (step derivation, role ladder, formatters) and the
fetch client. Interactive behaviour is verified by the production
build and a browser pass instead of adding a DOM testing dependency.

**Q19. How was this verified end-to-end?**
A. `npm test` (22 passed), `npm run build` (14 routes), backend
`pytest` (901 passed), and a browser check of the ticket page with
the backend running: login as agent, open CD-1002, run, watch the
12 steps poll, approve, send the reply; repeat as viewer and confirm
all controls stay disabled. A live API probe of the same flow caught
the approval-gate bug described in Q14b and re-verified the fix.

**Q20. What is Phase 13's place in the plan?**
A. The join phase: the console shell (Phase 12) meets the approval
workflow (Phases 10–11) on one screen. It depends on both and unblocks
nothing new — Phase 14 (evaluation and delivery) is next. The branch
was `feature/phase-13-ticket-workflow-screen`, PR against
`development`; TASKS.md P13-1…P13-4 are marked Completed ✅.

---

## Follow-ups a reviewer might ask

**Q21. If the backend is down mid-poll, does the screen crash?**
A. No. `usePolling` catches `NetworkError`, keeps the last good data,
and sets a banner flag; `ApiError` (e.g. 404/403) surfaces as a
message. A 401 clears the session and redirects to
`/login?reason=expired`.

**Q22. What if the user clicks Approve twice quickly?**
A. The form's busy state disables the buttons while the request is in
flight. A second request would be rejected by the backend anyway —
`decide()` only accepts a `pending` request — and the error is shown
in the form.

**Q23. Is the approval ID ever guessed or constructed in the UI?**
A. No. It comes only from the polled `WorkflowState.approval_request_id`.
If it is absent, the handler throws "No pending approval to decide on"
and the form shows the error instead of calling the API.

**Q24. What would you improve next?**
A. A server-sent-events or websocket channel could replace polling for
true real-time steps, and a DOM test harness would let the action
forms be tested directly. Both are deliberate non-goals for Phase 13 —
polling matches the offline demo and the contract, and the pure-logic
tests cover the decisions that matter.
