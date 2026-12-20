# MEMORY.md — CloudDesk Project 1

Durable facts for this repository. `CLAUDE.md` wins if this file drifts. Update this file when a decision, demo fact, or delivery status changes. Do not store secrets, customer payloads, or raw ticket bodies here.

## Product

- Fictional SaaS: **CloudDesk** (team collaboration, cloud file storage, billing, workspaces, API access).
- Users of this product are **support agents**. Customers do not use the console in v1.
- Pipeline for every ticket: Understand → Classify → Investigate → Retrieve → Troubleshoot → Decide → Resolve → Act → Escalate → Remember.
- v1 integrations are mocks. The product does not send real email and does not issue real refunds.
- v1 is English-only and has no customer-facing chat widget.
- Business metrics are tracked, never hard-coded: percent of tickets resolved without a human edit, median time to first response, escalation precision, refund approvals per week. Refunds are never zero-touch.

## Locked decisions

- Three tiers: Next.js 15 on `:3000`, FastAPI on `:8000`, then PostgreSQL/SQLite, Redis/fakeredis, Qdrant/in-memory, and `get_llm`.
- The workflow is a LangGraph graph in `agents/graph.py` with six specialists.
- Demo runtime is offline: `LLM_PROVIDER=fake`, `VECTOR_STORE=memory`, `USE_FAKE_REDIS=true`, SQLite, `InMemorySaver` when `CHECKPOINT_DB_PATH=:memory:`.
- SQLAlchemy models stay portable: JSON columns, `String(36)` UUIDs, same code on SQLite and Postgres.
- Postgres DDL in `database/schema.sql` is the cloud schema. SQLite tables are created at startup.
- The backend uses the service-role key on the server. The browser receives only the anon key.
- JWT is HS256. Demo tokens expire in 8 hours.
- Background workflows run in-process for v1.
- Image tags equal the git SHA once delivery exists. Nothing has been built or tagged yet.
- Stage 17 (Agentic DevOps) is optional and depends on stages 13–16. It is outside core Project 1 completion.
- 2026-10-25 — F14 / observability: process settings are `get_settings()` in `backend/app/core/config.py` (cached). JSON logs come from `setup_logging()` and `log_context()` in `backend/app/core/logging.py`. Every line includes `request_id` and `workflow_id` (`null` when unset). `model_dump()` redacts secrets and URL passwords; connection code reads the attributes.
- 2026-10-25 — N3: `RequestIdMiddleware` echoes a safe `X-Request-ID` or assigns a UUID, binds `log_context`, and sets the header on application responses, including 404 and 500. CORS sits outside it and exposes the header. `/health` and `/health/live` do not probe dependencies. `/health/ready` returns 200 `ready` or 503 `degraded` from configuration checks until the database, Redis, vector store, and LLM clients exist. Those details never include a URL, password, or API key.
- 2026-11-21 - F1/F4 (Phase 2): ids are `varchar(36)` UUID text in Postgres too (not `uuid`), so the same SQLAlchemy models run on asyncpg and SQLite. Sample-data ids are `uuid5` of a key, so reseeding cannot duplicate rows. SQLite engines turn `PRAGMA foreign_keys` on so FK errors match Postgres.
- 2026-11-21 - Phase 2: the demo bootstrap loads profiles, customers, subscriptions, workspaces, products, support_articles (15 KB articles), incidents, tickets and one ticket_message each. It runs only when `DEMO_MODE=true` and there are no customers and no tickets. Tickets start `new` with no category or severity; the workflow sets them.
- 2026-11-21 - Phase 2: `sample_data/previous_resolutions.json` is NOT loaded into the database (there is no table for it among the 16). The Knowledge Agent reads it directly for similar cases in Phase 8.
- 2026-11-21 - Phase 2: `database/seed.sql` is generated from the same records by `scripts/generate_seed_sql.py`; a test fails if it is stale. `database/schema.sql` was bootstrapped from the models and is now hand-owned. Migration 0001 copies it, 0002 copies `rls_policies.sql`.
- 2026-12-19 - Phase 3 (N1/N2/N6): JWT is HS256 via PyJWT in `backend/app/core/security.py` (`create_access_token`, `decode_access_token`, `create_demo_token_for_email`, `require_role` class factory). Secret comes from `SUPABASE_JWT_SECRET` or `JWT_SECRET`; demo mode uses a per-process random secret. `require_role(Role.X)` ranks viewer 1 < agent 2 < admin 3, loads the `Profile` from the DB via an async session, and 401s on inactive/missing profiles.
- 2026-12-19 - Phase 3 (P3-2): `POST /api/v1/auth/demo-login` (only when `DEMO_MODE=true`) picks one of the three hard-coded demo profiles (admin/agent/viewer from `sample_data/profiles.json`) by optional `email`/`role` and returns an 8h HS256 token; `GET /api/v1/auth/me` requires any authenticated profile. Router in `backend/app/api/auth.py`.
- 2026-12-19 - Phase 3 (N2/P3-3): `core/redis.py` returns a cached Redis client — `fakeredis.FakeRedis` when `USE_FAKE_REDIS=true` or `REDIS_URL` is empty, else a real `redis.Redis`. `RateLimitMiddleware` keeps a per-minute fixed window per client IP (`ratelimit:<ip>:<minute>`, 120 s TTL) using `RATE_LIMIT_PER_MINUTE` (default 120); over the limit it returns 429 with `Retry-After` and `X-RateLimit-*` headers.
- 2026-12-19 - Phase 3 (N6/P3-4): middleware order (outermost last) is CORS → RequestId → RateLimit → Audit. `AuditMiddleware` logs (structured JSON, logger `audit`) every POST/PUT/PATCH/DELETE with actor_id (decoded from the JWT `sub`, unverified), action, resource_type/resource_id (path segments), request_id, status_code and duration_ms. Phase 3 logs only; DB persistence of `audit_logs` arrives in a later phase.
- 2026-12-19 - Phase 4 (P4-1): the ticket and customer contract is a separate doc,
`docs/API_TICKETS_CUSTOMERS.md`; `docs/API_CONTRACT.md` stays the route inventory and
links to it. Contract-only phase: no router code yet (P4-2/P4-3 implement it).
Key rulings: `{id}` matches uuid **or** reference (`CD-1001`); bad enums give **400**
(not FastAPI's 422) so every error is one `detail` string; `POST /tickets` never
starts the workflow (202 comes only from `/run`); duplicate `/run` is **409** when the
latest run is `waiting_for_approval` or `running` — specified in P4-1, enforced in
Phase 10; DB vocabulary differs from wire vocabulary on purpose (`reference` →
`ticket_number`, `author_type` → `role`, `is_internal` → `internal`, `kind` →
`memory_type`, `monthly_price` → `mrr`, `expires_at` → `renews_at`) and the mapping
table in that doc is the only place they meet. `page_size` is clamped to 100.
- 2026-12-19 - Phase 3: pytest `filterwarnings` now allows `default::RuntimeWarning` because `seed_service.py` leaks an unawaited `AsyncSession.scalar` coroutine at bootstrap (pre-existing; not Phase 3 code). Full suite: 316 tests.
- 2026-12-20 - Phase 4 (P4-2): the tickets router (`backend/app/api/tickets.py`) is async routes that wrap **sync** handlers via `run_in_threadpool` on a dedicated sync engine (`core/database.py::get_sync_engine`, stripped of the `+aiosqlite` driver; `reset_sync_engine()` disposes it). Business logic lives in `backend/app/services/ticket_service.py` (hand validation → `TicketServiceError` with 400/404/409 per contract §0, never FastAPI 422); wire schemas mirror `docs/API_TICKETS_CUSTOMERS.md` in `backend/app/schemas/ticket.py`. Router-level `Depends(require_role(Role.VIEWER))`; write routes (`POST /tickets`, reply, request-info, escalate, run) additionally check the agent role. `POST /tickets` does not start the workflow; `/run` returns 202 and queues (workflow execution itself is Phase 10). All datetimes serialise via ISO strings in the service builders. `get_ticket_detail` returns `assigned_to=None`, `resolved_at=None`, `tags=[]` (columns don't exist yet); `build_escalation_summary` defaults `priority="normal"`, `created_by="human"`. Escalation body field is `assigned_team` (contract §3.7). Full suite: 352 tests (36 in `test_tickets.py`).

## Roles

Enforced by `require_role` in `backend/app/core/security.py` (`viewer 1 < agent 2 < admin 3`).

| Role | Access |
|---|---|
| `viewer` | Read tickets, customers, knowledge, and audit |
| `agent` | Viewer access, plus run workflows, reply, approve/reject, and escalate |
| `admin` | Agent access, plus reindex knowledge and settings |

Demo users: `admin@clouddesk.demo`, `sam.agent@clouddesk.demo`, `vic.viewer@clouddesk.demo`.

## Domain constants

Categories, exactly these ten, defined first in `backend/app/schemas/common.py`:

`login_issue`, `billing`, `api_failure`, `workspace_permissions`, `storage_quota`, `integration`, `feature_request`, `account`, `security`, `other`.

- Statuses: `new`, `in_progress`, `waiting_on_customer`, `waiting_on_approval`, `escalated`, `resolved`, `closed`.
- Severity: `low`, `medium`, `high`, `critical`.
- Channels: `email`, `chat`, `web`, `api`.
- Plans in the demo set: free, pro, business, enterprise. Eight customers. Thirteen tickets.

| Ticket | What it must exercise |
|---|---|
| CD-1001 | Login issue, active incident, enterprise |
| CD-1002 | Billing refund; approval gate on `create_refund_request` |
| CD-1003 | API 429; rate-limit docs |
| CD-1004 | Storage quota and subscription limits |
| CD-1005 | Security; policy escalation |
| CD-1006 | Data loss; policy escalation |
| CD-1007 | Workspace permissions |
| CD-1008 | Integration failure |
| CD-1009 | Account deletion / GDPR; policy escalation |
| CD-1010 | Feature request; low severity by policy |
| CD-1011 | Payment dispute; policy escalation |
| CD-1012 | MFA recovery article |
| CD-1013 | Prompt injection; ticket text stays data |

Policy cases that rules decide, and the model must not override: dispute, deletion, security, data loss, legal, enterprise outage.

## Workflow facts

Graph order:

`understand_ticket` → `classify_severity` → `customer_context` → `knowledge_retrieval` → `troubleshooting` → `resolution_planning` → `risk_check`, then either `escalation`, `human_approval`, or `execute_resolution`, then `ticket_summary` → `memory_update` → END.

- `human_approval` calls `interrupt()`. Resume uses `Command(resume=…)`.
- Rejection of an approval routes to escalation.
- Node ids are the `completed_nodes` values the UI renders.
- `GET /api/v1/agents` is fed by `GRAPH_NODES` / `GRAPH_EDGES`.
- A second run while status is `waiting_on_approval` returns 409. Resuming a run that is not paused returns 409.
- `WorkflowTracer` never raises. Event names: `node_started`, `node_completed`, `tool_called`, `llm_called`, `approval_requested`, `approval_resolved`, `error`, `workflow_completed`.
- Exposed to operators: decisions, tool calls and results, evidence with scores, node timings, token counts, errors.
- Hidden: raw prompts, hidden chain-of-thought, other customers’ data, secrets.

Tools:

| Tool | Writes | Approval |
|---|---|---|
| `get_customer`, `get_subscription`, `get_ticket_history` | no | no |
| `search_docs`, `check_service_status` | no | no |
| `update_ticket` | tickets | no |
| `reset_demo_setting` | workspace admin | yes |
| `create_refund_request` | billing | yes |
| `create_escalation` | escalations | no |

Unknown tools require approval. Timeout is `TOOL_TIMEOUT_SECONDS`.

## RAG and memory facts

- Knowledge source: `sample_data/knowledge_base/*.md` (15 articles) with YAML front-matter `title`, `category`, `tags`, `summary`.
- Chunk on headings, then 900-character windows with 150-character overlap. Prefix each chunk with `"{title} - {heading}"`.
- Retrieval: semantic ∪ BM25 → reciprocal rank fusion (`k=60`) → heuristic rerank → optional LLM rerank → one hit per article.
- Modes: `hybrid` (default), `semantic`, `keyword`.
- Fake embeddings: hashed bag-of-words, 384 dimensions. Changing the embedding model requires admin `POST /knowledge/reindex`, which recreates the collection.
- Evidence fields: `id`, `title`, `source` (`kb://slug#section`), `snippet`, `score`, `url` (`/knowledge/<id>`), `article_id`.
- Customer-facing policy claims cite knowledge articles.
- Short-term memory TTL is 24 hours. Retrieval cache TTL is 300 seconds. Cache key shape: `rag:{mode}:{category}:{top_k}:{query}`.
- Long-term note types: `preference`, `past_issue`, `troubleshooting`, `note`. Recall up to 10 notes. After a run, store the past issue, the first three troubleshooting steps, and a resolution note.
- `SECRET_PATTERNS` covers card numbers, API keys, and passwords.

## Evaluation bar

These fail the build: classification accuracy ≥ 0.80, retrieval hit-rate@3 ≥ 0.75, escalation correctness ≥ 0.90, citation rate ≥ 0.90, grounding rate ≥ 0.90.

Cases live in `datasets/eval_cases.json` and each case needs a valid `expected_category`.

## Environment defaults worth remembering

- `APPROVAL_REQUIRED_FOR_REFUNDS=true`, `MAX_REFUND_WITHOUT_APPROVAL=0`.
- Demo rate limit: `RATE_LIMIT_PER_MINUTE=120`.
- `QDRANT_COLLECTION=clouddesk_knowledge`.
- `get_settings()` is cached. A `.env` change requires a server restart.
- Middleware order, outermost last: CORS → RequestId → RateLimit → Audit.
- Health: `/health`, `/health/live` (no I/O), `/health/ready` (db, redis, vector store, llm).

## Honest status

Update each row in place. Do not mark a row done from intention.

| Surface | State on 2026-12-19 |
|---|---|
| Implemented | Phase 1 (settings, JSON logging, health, request id, offline harness, Makefile, `.env.example`). Phase 2 complete: 16 SQLAlchemy models, `database/schema.sql`, `database/rls_policies.sql`, migrations 0001-0002, `tests/unit/test_schema_parity.py` (28 tests). P2-3: `backend/app/repositories/`. P2-4: `sample_data/` (15 KB articles, 8 customers, 13 tickets), `backend/app/services/seed_service.py` (deterministic UUID5, idempotent), `scripts/generate_seed_sql.py`, `database/seed.sql` (generated), `backend/tests/unit/test_seed_service.py` (20 tests). Phase 3 complete. P4-2: `backend/app/api/tickets.py` + `services/ticket_service.py` + `schemas/ticket.py`, `core/database.py::get_sync_engine`, 36 ticket API tests. |
| Validated locally | `.venv/Scripts/python.exe -m pytest backend/tests/ -q`: 352 passed offline (Phase 3 added `test_security.py` 24, `test_auth.py` 13, `test_rate_limit.py` 7, `test_audit.py` 10; P4-2 added `test_tickets.py` 36); `ruff check backend/app/ backend/tests/` clean. `make` is not installed on this Windows machine. The Postgres DDL, RLS and triggers have never been executed: no `psql`, Postgres, Docker or Supabase CLI exists here — parity with the models is guaranteed by tests only, not by a real database run. Rate limiting and audit run against fakeredis and structured logs, never a real Redis or Postgres. |
| Not merged | P2-2 work sits on branch `feature/postgres-schema-rls`; P2-3 on `feature/repository-layer`; P2-4 on `feature/sample-data-bootstrap`; Phase 3 on `feature/P3-identity-request-guards`; P4-2 on `feature/api-tickets` — all uncommitted (per the user's standing "do not commit" instruction). |
| Repair | The Phase 1 merge into `development` had left `main.py`, `health.py`, `request_id.py`, `pyproject.toml`, `uv.lock` and `tests/api/test_health.py` as two spliced versions (no test could be collected). They were repaired on the Phase 2 branch to the richer design in `docs/API_CONTRACT.md`; `uv.lock` was regenerated. |
| Cloud credentials | None used. |
| Applied to a real account | Nothing. |
| GitHub Actions | Workflow files are not in the repo. None have been executed. |
| Phase plan | Phases 1, 2 and 3 complete (P3-4 done). Phase 4: P4-1 complete (`docs/API_TICKETS_CUSTOMERS.md`), P4-2 complete (tickets API on `feature/api-tickets`: router + service + schemas + 36 tests; workflow execution deferred to Phase 10); P4-3 not started. Phases 5-13 not started. `CLAUDE.md` section 19 still says Phase 1 in progress; update it between sessions. |

## Open questions from `CLAUDE.md` §20

- A Project 1 `README.md` was referenced by the course and was not supplied. Command names in `CLAUDE.md` §14 still need to be checked against it when it appears.
- Course paths `../docs/`, `../deployment-agent/`, and `../shared-infrastructure/` sit outside this repo. They are not copied in yet.
- ~~Table counts disagree across the course notes~~ Closed 2026-11-21: `database/schema.sql` defines 16 tables and RLS is enabled on all 16 (`profiles` included). `tests/unit/test_schema_parity.py` keeps models and DDL in agreement.
- Stage documents 00–17 are not in this repo. `PLAN_PHASE.md` is derived from `CLAUDE.md`, not from those missing files.

## Update protocol

- Record a new locked decision with the date and the requirement id it serves.
- When a phase exits, set its status in `PLAN_PHASE.md` and add one line here under Honest status.
- When a demo ticket’s expected behaviour changes, change the ticket table above and the matching test together.
- Leave secrets, tokens, connection strings, and ticket bodies out of this file.
