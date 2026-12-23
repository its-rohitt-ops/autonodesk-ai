# Phase 12 — Interview Q&A (Console Shell)

**Phase:** P12-1 → P12-4 · Next.js 15 frontend, typed API client, demo login,
role-aware layout, read-only pages.

---

## 1. Architecture

**Q: Why is the frontend a separate program from the backend?**
A: Separation of concerns. The backend owns data, rules and the workflow; the
frontend owns presentation. They communicate over a documented HTTP contract
(`docs/API_CONTRACT.md`). Either side can change without the other, and each can
be tested independently. This is the standard three-tier shape in `CLAUDE.md §4`.

**Q: Why Next.js App Router instead of a plain React SPA?**
A: App Router gives file-based routing, a route group `(dashboard)` for shared
chrome without changing URLs, and server components where we want them. It is
also the framework the project standardised on (CLAUDE.md §11).

**Q: How do the frontend and backend find each other?**
A: One build-time variable, `NEXT_PUBLIC_API_URL` (default
`http://localhost:8000`). In Docker it becomes `http://backend:8000`. Pages never
hard-code hosts.

**Q: What does `output: "standalone"` in `next.config.ts` do?**
A: It makes the build emit a self-contained server bundle, so the Phase 14
Docker image does not need `node_modules` at runtime.

---

## 2. P12-1 — App shell and navigation

**Q: What is the shell?**
A: `app/layout.tsx` (root metadata + CSS), the `(dashboard)` route group with
`DashboardShell` (sidebar + header + main), home and login pages, and a
hand-written UI kit (`components/ui/*`). Pages start as skeletons.

**Q: Why declare navigation once in `nav.ts`?**
A: Single source of truth. The sidebar renders from `NAV_ITEMS`; there is no
second copy of hrefs to drift out of sync. Adding a page = one entry + one
folder under `app/(dashboard)/`.

**Q: Why a hand-written UI kit instead of a component library?**
A: The project standard (CLAUDE.md §11) is plain Tailwind, no UI library, no
gradients. The kit is small (button, card, pills, states), high-contrast, and
fits support workflows. It also keeps the bundle small and the design honest.

---

## 3. P12-2 — Typed API client

**Q: Why one `lib/api.ts` instead of `fetch` in each page?**
A: One place owns the base URL, the Bearer token, the 401 → login redirect and
the error taxonomy. Pages cannot forget the token or invent their own error
handling.

**Q: What is the difference between `NetworkError` and `ApiError`?**
A: `NetworkError` = `fetch` threw before any response (backend down, offline).
The UI keeps last-good data and shows a banner. `ApiError` = the server answered
with a non-2xx and a `detail`; the UI shows that message. Hooks split on this.

**Q: Why do types live in `lib/types.ts` and mirror the backend?**
A: CLAUDE.md §12: contract, backend schema and frontend types change together.
The types were checked against the real `schemas/{common,ticket}.py` and
`services/{ticket,customer}.py` — e.g. ticket summaries have no
`approval_status` field yet, and the types reflect that instead of pretending.

**Q: What is `usePolling` for?**
A: The ticket screen re-asks `workflow` + `events` every 2 s so the 12-step
progress advances live. `useFetch` is the one-shot version for list pages.

**Q: Why do some API methods (`dashboardSummary`, `agentsOverview`, `auditLogs`,
`settings`) exist if the backend has no router for them?**
A: They are typed against the contract so pages can land read-only; callers use
`EndpointPendingState` (honest "waiting on its backend route") until the P13
backend backfill. No fake data.

---

## 4. P12-3 — Login and role-aware layout

**Q: How does demo login work?**
A: Pick one of three demo profiles (`admin@clouddesk.demo`,
`sam.agent@clouddesk.demo`, `vic.viewer@clouddesk.demo`); `POST
/api/v1/auth/demo-login` returns a JWT; `saveSession` stores it in
`localStorage` plus the user record. No passwords in v1 (DEMO_MODE).

**Q: Where is the role ladder enforced?**
A: Truth lives in the backend (`require_role`: viewer 1 < agent 2 < admin 3 →
403). The frontend mirrors it in `lib/role.ts` (`hasRole`, `canAct`, `isAdmin`)
to disable/hide affordances — politeness only. A 401 clears the session and
redirects to `/login?reason=expired`.

**Q: Is the `DashboardShell` guard a security boundary?**
A: No — it is client-side. It keeps logged-out browsers out of the shell; the
backend refuses unauthenticated and under-privileged calls regardless.

**Q: Why store the token in `localStorage`?**
A: Simplest for a demo with no real credentials. The trade-off (any JS on the
origin can read it) is documented; production would use `HttpOnly` cookies.

---

## 5. P12-4 — Read-only pages

**Q: Which pages are live vs. pending?**
A: Live: dashboard (tickets + approvals + health), tickets list and detail,
customers list and detail, knowledge search, escalations (pending approvals).
Pending backend routes: `/agents`, `/audit`, `/settings` (typed, honest empty
state).

**Q: How does the 12-step workflow panel work?**
A: `lib/workflowSteps.ts` derives step states purely from `WorkflowState`
(`completed_nodes`, `current_node`, `waiting_for_approval` status) in the same
order as `GRAPH_NODES` (`agents/nodes/__init__.py`). The component only renders
✓ / ● / ⏸ / ○ marks. The derivation is unit-tested.

**Q: What happens when the connection drops mid-poll?**
A: `usePolling` keeps the last good payload and shows a `NetworkBanner`;
polling continues. A server error shows an error state with retry.

**Q: Why are all pages read-only in this phase?**
A: Phase 13 owns actions (run workflow, approve/reject, reply, escalate).
Phase 12 proves the shell, client, auth and data paths first, so Phase 13 only
adds controls to existing pages.

---

## 6. Testing and verification

**Q: What tests exist for the frontend?**
A: Vitest unit tests under `frontend/__tests__/` — `format` (dates, costs,
durations), `workflowSteps` (12 steps, done/active/waiting derivation,
approval gate), `role` (ladder), and the API client (query strings, `ApiError`,
`NetworkError`). Run: `cd frontend && npm test`.

**Q: How was this verified without Node installed?**
A: Honestly: backend regression (898 pytest tests passed); frontend code was
written against the documented contract and reviewed statically. `npm install`,
`npm test` and `npm run build` still need to be run on a Node-equipped machine
— that is the first verification step for the reviewer.

**Q: What changed in `.gitignore`?**
A: One line: `next-env.d.ts` (generated by `next build`). The Phase 12 section
(`node_modules/`, `.next/`, `out/`, `.turbo/`, `coverage/`) already existed.

---

## 7. Trade-offs and next steps

**Q: What would you do differently with more time?**
A: (1) Move tokens to `HttpOnly` cookies. (2) Replace 2 s polling with
server-sent events or WebSockets for the workflow panel. (3) Add Playwright
smoke tests for login → ticket → approve. (4) Build the missing backend routers
(dashboard, escalations, agents, audit, settings) so the pending pages populate.

**Q: What is the biggest risk in this phase?**
A: Type drift — the frontend types vs. the backend schemas. Mitigated by the
§12 rule (change contract + schema + types together) and by unit tests that pin
the workflow-step derivation.
