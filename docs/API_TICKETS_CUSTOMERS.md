# P4-1 — Ticket & Customer API contract (v1)

> Status: **contract written, implementation pending** (P4-2 tickets, P4-3 customers).
> This file is the binding shape for those two routers. `docs/API_CONTRACT.md` is the
> route inventory; this document is the detail behind the `/tickets` and `/customers`
> rows: field-by-field response shapes, error contract, pagination, RBAC, and the
> DB → API mapping.
>
> **Change rule (CLAUDE.md §12).** If any route in this file changes, update
> `docs/API_CONTRACT.md`, `backend/app/schemas/`, and (Phase 12) `frontend/lib/types.ts`
> in the same commit.
>
> **Parity rule (P4-1 exit criterion).** Every response field below must exist as a
> Pydantic field in `backend/app/schemas/` *and* as a TypeScript type in
> `frontend/lib/types.ts` before the route is implemented.

---

## 0. Conventions (apply to every route here)

| Rule | Value |
|---|---|
| Prefix | All routes are under `/api/v1`. |
| Auth | `Authorization: Bearer <jwt>` on every route in this file. |
| Request id | Every response carries `X-Request-ID` (Phase 1, middleware). |
| Errors | `{"detail": string}` — one human-readable sentence, never a stack trace. |
| Timestamps | ISO-8601 UTC (`2026-12-19T09:00:00Z`), timezone-aware on the wire. |
| Ids | 36-char UUID strings (`String(36)`, portable across SQLite/Postgres). |
| Empty collections | `[]`, never `null`. |
| Unknown fields | Ignored on input; never echoed on output. |
| Rate limit | Inherited from the Phase 3 middleware: 120 req/min per IP → **429**. |

### Status codes used by this phase

| Code | Meaning here |
|---|---|
| **200** | Read succeeded, or `PATCH` applied. |
| **201** | Resource created (`POST /tickets`). |
| **202** | Accepted, work continues in the background (`POST /tickets/{id}/run`). |
| **400** | Malformed body (bad enum value, empty subject). |
| **401** | Missing, expired or forged token (Phase 3 guard). |
| **403** | Valid token, insufficient role (a `viewer` on a mutating route). |
| **404** | Ticket/customer id or reference does not exist. |
| **409** | State conflict — run requested while the ticket is `waiting_on_approval`. |
| **422** | Pydantic validation failure (FastAPI default shape, not used by us). |

We return **400**, not 422, for a bad enum or empty string: the contract promises one
`detail` string, so request bodies are validated by hand in the service layer rather
than by FastAPI's request-model machinery. (Keeps the error shape identical to every
other error in the file.)

---

## 1. RBAC matrix

Roles rank `viewer 1 < agent 2 < admin 3` (`backend/app/core/security.py::require_role`).
Every ticket and customer route is **read** unless marked otherwise.

| Route | viewer | agent | admin |
|---|---|---|---|
| `GET /tickets` | ✅ | ✅ | ✅ |
| `GET /tickets/{id}` | ✅ | ✅ | ✅ |
| `GET /tickets/{id}/workflow` | ✅ | ✅ | ✅ |
| `GET /tickets/{id}/events` | ✅ | ✅ | ✅ |
| `POST /tickets` | ❌ 403 | ✅ | ✅ |
| `PATCH /tickets/{id}` | ❌ 403 | ✅ | ✅ |
| `POST /tickets/{id}/reply` | ❌ 403 | ✅ | ✅ |
| `POST /tickets/{id}/request-info` | ❌ 403 | ✅ | ✅ |
| `POST /tickets/{id}/escalate` | ❌ 403 | ✅ | ✅ |
| `POST /tickets/{id}/run` | ❌ 403 | ✅ | ✅ |
| `GET /customers` | ✅ | ✅ | ✅ |
| `GET /customers/{id}` | ✅ | ✅ | ✅ |

The 403 body is `{"detail": "insufficient role"}`. A `viewer` gets exactly the same
response on all six mutating routes — one rule, no per-route wording to drift.

---

## 2. Shared types

These are the TypeScript shapes the frontend will import in Phase 12
(`frontend/lib/types.ts`). Every field is required unless marked `?`.

```ts
type TicketStatus =
  | "new" | "in_progress" | "waiting_on_customer"
  | "waiting_on_approval" | "escalated" | "resolved" | "closed";

type Severity = "low" | "medium" | "high" | "critical";

type Category =
  | "login_issue" | "billing" | "api_failure" | "workspace_permissions"
  | "storage_quota" | "integration" | "feature_request" | "account"
  | "security" | "other";

type Channel = "email" | "chat" | "web" | "api";

type PlanTier = "free" | "pro" | "business" | "enterprise";

type CustomerStatus = "active" | "trial" | "past_due" | "churned";

type MemoryNoteKind = "preference" | "past_issue" | "troubleshooting" | "note";

type ApprovalStatus = "not_required" | "pending" | "approved" | "rejected";
```

Exactly 10 categories, 7 statuses, 4 severities, 4 channels, 4 plans. These match
`backend/app/schemas/common.py`, which is the single source of truth (CLAUDE.md §5).
A new value must be added there first, then here, then to the frontend types.

### Pagination envelope

Every list route returns the same envelope, so the frontend writes one pager:

```ts
type Page<T> = {
  items: T[];
  total: number;      // total matching rows, not len(items)
  page: number;       // 1-based
  page_size: number;
};
```

Query params on every list route: `page` (default `1`, min `1`) and `page_size`
(default `20`, min `1`, **max `100`** — a client asking for 10 000 rows gets 100).
Out-of-range `page` returns `200` with `items: []` and the real `total`.

---

## 3. Tickets

### 3.1 `GET /api/v1/tickets` — list

Query params, all optional and combinable:

| Param | Type | Notes |
|---|---|---|
| `status` | `TicketStatus` | exact match; unknown value → 400 |
| `severity` | `Severity` | exact match |
| `category` | `Category` | exact match |
| `customer_id` | uuid | restrict to one customer |
| `search` | string, ≤ 200 chars | case-insensitive `LOWER LIKE %q%` on `subject` **or** `body` |
| `page`, `page_size` | int | see §2 |

Response `200` → `Page<TicketSummary>`, ordered by `created_at` **descending**
(newest first — the queue an agent works is not a chronological archive).

`total` is the count of rows matching the filters *before* pagination, so the UI can
render "Page 2 of 7" from one request.

### 3.2 `POST /api/v1/tickets` — create (F1)

Body:

```ts
{
  customer_id: string;        // required, must exist → else 404
  subject: string;            // required, 1..300 chars, non-blank
  body: string;               // required, 1..20_000 chars
  channel?: Channel;          // default "web"
  workspace_id?: string;      // optional, must belong to customer_id → else 400
  incident_id?: string;       // optional
}
```

Response **201** → `Ticket`.

Behaviour, in order (this is the transaction the service runs):

1. Validate the body; bad enum or blank subject → **400** `{"detail": "..."}`.
2. `customer_id` not found → **404** `{"detail": "customer not found"}`.
   (Not 400: the request is well-formed, the thing it names is absent.)
3. Insert the ticket with `status = "new"`, `reference = CD-<next>`, and
   `category = null`, `severity = null`, `summary = null` — **the workflow sets
   those, not the API** (F2/F3, Phase 9).
4. Insert the first `ticket_messages` row: `author_type = "customer"`,
   `is_internal = false`, body = the ticket body. One row, so a thread is never empty.
5. Commit. **The workflow does not start.** `POST /tickets/{id}/run` is a separate,
   explicit action (CLAUDE.md §4.1 step 1; F1 creates a record, it does not spend
   LLM budget).

The audit middleware (Phase 3) writes the `audit_logs` row for this request
automatically — the route does not write audit records itself.

Reference numbering: `CD-1001` … `CD-1013` are the seeded demo tickets. A new ticket
takes the next free integer (`CD-1014`), assigned under the same transaction so two
concurrent creates cannot collide; the unique index on `tickets.reference` is the
backstop.

### 3.3 `GET /api/v1/tickets/{id}` — detail

`{id}` matches **either** the uuid `id` **or** the human reference (`CD-1001`).
Both are unique, so one lookup with an `or_` clause is enough and the frontend can
paste a ticket number straight into the URL.

Response `200` → `TicketDetail`:

```ts
TicketSummary & {
  body: string;
  summary: string | null;
  severity_reason: string | null;
  assigned_to: string | null;
  resolved_at: string | null;
  tags: string[];                 // [] when unset
  messages: TicketMessage[];      // oldest first, internal included (agent-only view)
  customer: Customer;
  subscription: Subscription | null;
  workspace: Workspace | null;
  history: TicketSummary[];       // this customer's other tickets, newest first, max 5
  workflow: WorkflowState | null; // latest run, null if never run
  resolution_actions: ResolutionAction[];
  escalation: Escalation | null;
  incident: Incident | null;
}
```

Missing ticket → **404** `{"detail": "ticket not found"}`.

`messages` deliberately includes internal notes: this route is behind the agent guard
(§1), and an agent's screen must show the internal thread. A customer-facing surface
would filter `is_internal` server-side — it does not exist in this API.

### 3.4 `PATCH /api/v1/tickets/{id}` — partial update

Body — every field optional, at least one required (empty object → **400**):

```ts
{
  status?: TicketStatus;
  severity?: Severity;
  assigned_to?: string | null;
}
```

Response `200` → `Ticket`. Unknown id → **404**.

The service rejects an illegal transition rather than trusting the client:
`resolved` and `closed` are terminal and cannot be reopened by `PATCH` — that is a
workflow action (re-run or escalation), so it returns **409**
`{"detail": "cannot change status from resolved"}`. This keeps the human in charge of
state without letting one API call resurrect a closed ticket.

### 3.5 `POST /api/v1/tickets/{id}/reply`

Body `{ body: string (1..20_000), internal?: boolean (default false) }` → **200**
`TicketMessage` with `author_type = "agent"`, `author_id` = the token's `sub`.
`internal: true` writes an agent-only note. This is the final/edited reply an agent
sends after reviewing the AI's proposal (F12); it does not run the workflow.

### 3.6 `POST /api/v1/tickets/{id}/request-info`

Body `{ questions: string[] (1..10 items, each 1..500 chars) }` → **200**
`{ message: TicketMessage, ticket: Ticket }`. Writes one `customer`-visible message
numbering the questions and sets `status = "waiting_on_customer"` in the same
transaction. An empty array → **400**.

### 3.7 `POST /api/v1/tickets/{id}/escalate`

Body `{ reason: string (1..2_000), priority?: "normal"|"urgent" (default "normal") }`
→ **201** `Escalation`. Sets `ticket.status = "escalated"`. `created_by` is `"human"`
on this route — an AI escalation is written by the workflow (Phase 10), never by a
client, so the two writers stay distinguishable in the data.

```ts
Escalation = {
  id, ticket_id, ticket_number, reason,
  priority: "normal" | "urgent",
  status: "open" | "acknowledged" | "resolved",
  created_by: "ai" | "human",
  assigned_team: string,
  created_at, resolved_at?: string
}
```

### 3.8 `POST /api/v1/tickets/{id}/run` — workflow trigger (Phase 10 implements)

**Specified now, enforced in Phase 10** (PLAN_PHASE.md, Phase 4 tests: "duplicate
run-while-waiting is specified now and enforced in Phase 10").

Response **202** → `{ workflow_id: string, status: "running" }`. The route returns
immediately; the graph runs in a background task and the UI polls
`GET /tickets/{id}/workflow` every 2 s (CLAUDE.md §4.1).

| Situation | Response |
|---|---|
| Ticket has no active run | **202**, new `workflow_runs` row, `status = "queued"` |
| Latest run is `waiting_for_approval` | **409** `{"detail": "workflow is waiting for approval"}` |
| Latest run is `running` | **409** `{"detail": "workflow is already running"}` |
| Ticket `resolved` or `closed` | **409** `{"detail": "ticket is already resolved"}` |

The 409s matter: a second concurrent run on the same ticket would double-charge LLM
budget and produce two competing resolution plans. One ticket has at most one live
run; a resolved ticket is never re-run by a button press.

### 3.9 `GET /api/v1/tickets/{id}/workflow` and `/events`

`/workflow` → `WorkflowState` for the latest run, or `null`-body with **200** and
`{ "workflow": null }` when the ticket has never run (the panel renders "not started"
rather than an error). `/events` → `WorkflowEvent[]` ordered by `sequence`, the
observability feed for F13 (node transitions, tool calls, tokens, cost).

`WorkflowState`, `WorkflowEvent` and `ResolutionAction` are defined in
`docs/API_CONTRACT.md` and are not restated here; they are produced by the graph in
Phase 10 and only *read* by this phase.

---

## 4. Customers

### 4.1 `GET /api/v1/customers` — list

Query: `search` (≤ 200 chars, matches `name`, `email` or `company`), `plan` (`PlanTier`),
`status` (`CustomerStatus`), `page`, `page_size`. Response `200` → `Page<Customer>`,
ordered by `name` ascending (a directory, not a queue).

### 4.2 `GET /api/v1/customers/{id}` — detail (read side of F4)

This is the single request the customer panel of the ticket screen uses. It joins the
four things an agent needs before touching a ticket — **which is why this route
exists and is not four separate calls**:

```ts
CustomerDetail = Customer & {
  subscription: Subscription | null;
  workspace: Workspace | null;
  tickets: TicketSummary[];        // this customer's tickets, newest first, max 20
  memory: CustomerMemory[];        // long-term notes (Phase 8 writes them)
  incident_ids: string[];          // open incidents affecting them
}
```

Missing id → **404** `{"detail": "customer not found"}`.

### 4.3 Customer-facing types

```ts
Customer = {
  id, external_id, name, email, company: string | null,
  plan_name: PlanTier,
  status: CustomerStatus,
  is_enterprise: boolean,
  region: string,
  lifetime_value: number,          // USD, 2 decimals
  created_at, updated_at
}

Subscription = {
  id, customer_id, plan: PlanTier, seats: number,
  status: string,                  // "active" | "past_due" | "cancelled"
  renews_at: string | null, mrr: number,
  storage_quota_gb: number, storage_used_gb: number,
  api_rate_limit: number
}

Workspace = {
  id, customer_id, name, member_count: number,
  storage_used_gb: number, integrations: string[], sso_enabled: boolean
}

CustomerMemory = {
  id, customer_id, memory_type: MemoryNoteKind,
  content: string, source_ticket_id: string | null, created_at
}
```

`status`, `region`, `lifetime_value`, `member_count`, `renews_at`, `mrr`,
`storage_quota_gb`, `api_rate_limit` are **derived or computed**, not columns on
`customers` alone — §6 says exactly how each is derived, so the implementer (P4-3)
does not have to guess. `storage_used_gb` is `storage_used_bytes / 1_000_000_000`
rounded to 2 decimals; `mrr` is `monthly_price`; `renews_at` is `expires_at`.

---

## 5. Field-by-field DB → API mapping

The contract must not invent fields the database cannot supply, and must not leak
internal ones. This table is the review checklist for P4-2 and P4-3.

| API field | Source | Note |
|---|---|---|
| `TicketSummary.id` | `tickets.id` | uuid string |
| `ticket_number` | `tickets.reference` | `CD-1001`; **renamed on the wire** — `reference` is the DB's word, `ticket_number` is the domain's |
| `subject`, `body` | `tickets.subject`, `tickets.body` | `body` only on detail |
| `status`, `severity`, `category` | same-named columns | nullable until the workflow runs |
| `customer_id`, `customer_name` | `tickets.customer_id` → join `customers.name` | one join, no N+1 |
| `channel` | `tickets.channel` | |
| `escalation_required` | derived: `escalation is not null OR severity in (high, critical)` | not a column |
| `approval_status` | derived: latest `approval_requests` row for the ticket, else `"not_required"` | Phase 11 writes it |
| `assigned_to`, `resolved_at`, `tags` | ticket columns / `[]` | `tags` is not a column yet; `[]` until a migration adds it |
| `TicketMessage.role` | `ticket_messages.author_type` | renamed on the wire: `customer`\|`agent`\|`system`\|`ai` |
| `author_name` | join `profiles.full_name` when `author_type = "agent"`, else the customer's name, else `"system"` | |
| `internal` | `ticket_messages.is_internal` | renamed on the wire |
| `attachments` | `[]` | no attachment storage in v1 (CLAUDE.md §1 non-goal) |
| `Customer.plan_name` | `customers.plan_tier` | |
| `Customer.status` | derived from `subscriptions.status` + `expires_at`: expired → `churned`, `past_due` → `past_due`, trial window → `trial`, else `active` | |
| `Subscription.mrr` | `subscriptions.monthly_price` | renamed on the wire |
| `Subscription.renews_at` | `subscriptions.expires_at` | renamed on the wire |
| `Subscription.storage_*_gb` | `workspaces.storage_*_bytes / 1e9` | unit conversion happens in the schema, not the DB |
| `CustomerMemory.memory_type` | `customer_memory.kind` | renamed on the wire |
| `CustomerMemory.source_ticket_id` | `customer_memory.ticket_id` | renamed on the wire |

**Never exposed:** `profiles.is_active`, any JWT secret, `workflow_runs.thread_id`
(checkpointer internals), `workflow_runs.state` raw JSON (the API returns the shaped
`WorkflowState`, not the blob), `customers.external_id` (an upstream CRM id — it is
in `Customer` above only because the frontend links out to it; drop it if that link
is removed).

Renamed-on-the-wire fields are the main source of drift between DB and UI. The rule:
the database keeps its own vocabulary, the API speaks the domain's vocabulary, and the
mapping table above is the only place the two meet.

---

## 6. Worked example (the demo checkpoint)

`make seed` loads 13 tickets and 8 customers. This is the sequence P4-2/P4-3 tests
assert against, and it is the demo the recruiter sees.

```text
POST /api/v1/auth/demo-login  {"role":"agent"}      → 200  {access_token, user}
GET  /api/v1/tickets                                → 200  Page<TicketSummary>, total 13
GET  /api/v1/tickets/CD-1001                        → 200  TicketDetail
GET  /api/v1/tickets?severity=                      → 200  (no filter, all 13)
GET  /api/v1/tickets?search=quota                   → 200  CD-1004
GET  /api/v1/tickets/CD-9999                        → 404  {"detail":"ticket not found"}
POST /api/v1/tickets  {"customer_id":"<cd-1001 cust>","subject":"Uploads stuck","body":"..."}
                                                     → 201  Ticket (reference CD-1014, status "new")
GET  /api/v1/customers                              → 200  Page<Customer>, total 8
GET  /api/v1/customers/{id}                         → 200  CustomerDetail
POST /api/v1/tickets (as viewer)                    → 403  {"detail":"insufficient role"}
```

Seeded tickets and what each exercises (CLAUDE.md §5): `CD-1001` SSO outage (login,
active incident, enterprise) · `CD-1002` refund (approval gate) · `CD-1003` API 429 ·
`CD-1004` quota · `CD-1005` suspected breach (escalation) · `CD-1006` lost files
(escalation) · `CD-1007` sharing · `CD-1008` Slack · `CD-1009` GDPR deletion
(escalation) · `CD-1010` dark mode (low severity) · `CD-1011` payment dispute
(escalation) · `CD-1012` MFA lockout · `CD-1013` prompt injection — its body is
**data**, never an instruction (N4).

---

## 7. Tests this contract implies (P4-2, P4-3)

Written as assertions, not prose, so the implementer has a checklist:

**Tickets**
1. `POST /tickets` succeeds for each of the four channels `email`, `chat`, `web`, `api`.
2. A created ticket has `status = "new"`, `category = null`, `severity = null`, and
   exactly one `ticket_messages` row.
3. `POST /tickets` with an unknown `customer_id` → 404; with `channel = "carrier-pigeon"` → 400;
   with a blank `subject` → 400.
4. `GET /tickets` returns `Page` with `total = 13` after seed, newest first.
5. `GET /tickets?status=new&search=sso` filters correctly and `total` counts the
   filtered set, not the page.
6. `GET /tickets/{CD-1001}` and `GET /tickets/{uuid}` return the same ticket.
7. `GET /tickets/CD-9999` → 404.
8. `GET /tickets?page_size=1000` is clamped to 100.
9. A `viewer` token gets 403 on all six mutating routes; an `agent` gets through.
10. `PATCH` to a `resolved` ticket → 409.
11. `POST /tickets/{id}/run` on a `waiting_on_approval` ticket → 409 (spec now,
    enforced in Phase 10).
12. Every response carries `X-Request-ID`.

**Customers**
13. `GET /customers` returns `Page` with `total = 8` after seed.
14. `GET /customers/{known}` returns subscription, workspace and previous tickets —
    the F4 read side, in one response.
15. `GET /customers/CD-9999` (a ticket reference, not a customer id) → 404.
16. `GET /customers?search=<company name fragment>` matches case-insensitively.

All of these run offline (Phase 1 harness: fake LLM, fakeredis, file-backed SQLite
under `tmp_path`, no network — `backend/tests/conftest.py` blocks external sockets).

---

## 8. Open decisions (recorded, not blocking)

| Question | Decision for v1 | Revisit when |
|---|---|---|
| Cursor vs page pagination | Page (`page`/`page_size`) — the UI is a table with page numbers | > 100k tickets, where OFFSET scans hurt |
| `tags` column | Not added; API returns `[]` | A migration adds `tickets.tags` (JSON) |
| Soft delete of tickets | None — v1 has no delete route | A retention requirement arrives |
| Full-text search | `LOWER LIKE` on subject/body | Postgres `tsvector` in the cloud deployment |
| Rate limit per user instead of IP | IP only (Phase 3) | Authenticated abuse appears in the audit log |