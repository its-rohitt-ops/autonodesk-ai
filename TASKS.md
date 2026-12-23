# CloudDesk Support — Task tracker

> Concise checklist for GitHub-visible progress.
> Full plan: `PLAN.md` · Phase exit criteria: `PLAN_PHASE.md` · Spec: `CLAUDE.md`

**Branch convention:** `feature/<repo-name>` (one feature branch per sub-task; open the PR against `development`)
**Status:** All 62 tasks `Completed ✅` (Phases 1–14 done; Phase 14 merged in PR #33). No tasks pending.

Sub-tasks in the same phase that do not share files can be open at the same time. Do not stack a branch on another feature branch. Merge the listed predecessor first when a row names one.

`PLAN_PHASE.md` is still the exit-criteria spec. This file is the execution order, arranged so a phase waits only on the contract it uses.

---

## Phase 1 — Runtime skeleton

> Depends on: nothing. Unblocks: every later phase.
> Merge order: P1-1 first. P1-2 and P1-4 in parallel after it. P1-3 after P1-2.

| Task | Branch | Status |
|------|--------|--------|
| P1-1 · Settings and JSON logging | `feature/backend-config-logging` | Completed ✅ |
| P1-2 · Health routes and request-id middleware | `feature/backend-health-request-id` | Completed ✅ |
| P1-3 · Offline pytest harness | `feature/test-harness-offline` | Completed ✅ |
| P1-4 · Makefile and `.env.example` | `feature/makefile-env-example` | Completed ✅ |

---

## Phase 2 — Persistence and demo data

> Depends on: P1-1. Unblocks: Phases 3, 4, 5, 6, and 8.
> Merge order: P2-1 first. P2-2 and P2-3 in parallel after it. P2-4 after P2-3.

| Task | Branch | Status |
|------|--------|--------|
| P2-1 · SQLAlchemy entities and category enum | `feature/sqlalchemy-entities` | Completed ✅ |
| P2-2 · Postgres schema, RLS, and migrations | `feature/postgres-schema-rls` | Completed ✅ |
| P2-3 · Repository layer | `feature/repository-layer` | Completed ✅ |
| P2-4 · Sample data and demo bootstrap | `feature/sample-data-bootstrap` | Completed ✅ |

---

## Phase 3 — Identity and request guards

> Depends on: P1-2 and P2-1. Unblocks: protected routes in Phase 4 and Phase 12.
> Merge order: P3-1 and P3-3 in parallel. P3-2 after P3-1. P3-4 last (it owns middleware order).

| Task | Branch | Status |
|------|--------|--------|
| P3-1 · JWT and `require_role` | `feature/jwt-rbac` | Completed ✅ |
| P3-2 · Demo auth routes and tokens | `feature/auth-demo-tokens` | Completed ✅ |
| P3-3 · Redis rate limit | `feature/rate-limit-redis` | Completed ✅ |
| P3-4 · Audit middleware and middleware order | `feature/audit-middleware` | Completed ✅ |

---

## Phase 4 — Support API

> Depends on: P2-3 and P3-1. Unblocks: Phase 12. Does not block Phases 5, 6, or 7.
> Merge order: P4-1 first, so ticket and customer work share a written contract. P4-2 and P4-3 in parallel after it.

| Task | Branch | Status |
|------|--------|--------|
| P4-1 · Ticket and customer API contract | `feature/api-contract-docs` | Completed ✅ |
| P4-2 · Ticket API | `feature/api-tickets` | Completed ✅ |
| P4-3 · Customer API | `feature/api-customers` | Completed ✅ |

---

## Phase 5 — Knowledge pipeline

> Depends on: P2-4. Parallel with: Phases 4, 6, 7, and 12.
> Merge order: P5-1, then P5-2, then P5-3, then P5-4. This phase is a pipeline; the surrounding phases are not.

| Task | Branch | Status |
|------|--------|--------|
| P5-1 · Knowledge articles and chunking | `feature/rag-chunking` | Completed ✅ |
| P5-2 · Vector store and fake embeddings | `feature/rag-vector-store` | Completed ✅ |
| P5-3 · Hybrid retriever | `feature/rag-hybrid-retriever` | Completed ✅ |
| P5-4 · Ingest command and knowledge API | `feature/rag-ingest-api` | Completed ✅ |

---

## Phase 6 — Tools and mocks

> Depends on: P2-3. Parallel with: Phases 4, 5, 7, and 12.
> Merge order: P6-1 and P6-4 in parallel. P6-2 and P6-3 in parallel after both.

| Task | Branch | Status |
|------|--------|--------|
| P6-1 · Tool registry and policy | `feature/tool-registry-policy` | Completed ✅ |
| P6-2 · Read-only support tools | `feature/tools-read-only` | Completed ✅ |
| P6-3 · Approval-gated write tools | `feature/tools-approval-gated` | Completed ✅ |
| P6-4 · Mock integrations | `feature/integrations-mock` | Completed ✅ |

---

## Phase 7 — Rules and guardrails

> Depends on: P2-1. Parallel with: Phases 4, 5, 6, and 12.
> Merge order: all four branches can be open together. They live in separate modules.

| Task | Branch | Status |
|------|--------|--------|
| P7-1 · Escalation and severity rules | `feature/policy-rules` | Completed ✅ |
| P7-2 · Injection wrapping and security preamble | `feature/guardrail-injection` | Completed ✅ |
| P7-3 · Customer output validation | `feature/guardrail-output-validation` | Completed ✅ |
| P7-4 · Secret scrub | `feature/guardrail-secret-scrub` | Completed ✅ |

---

## Phase 8 — Memory

> Depends on: P2-3 and P7-4. Parallel with: Phase 12. Does not wait for the graph.
> Merge order: P8-1 and P8-2 in parallel. P8-3 after both.

| Task | Branch | Status |
|------|--------|--------|
| P8-1 · Short-term Redis facade | `feature/memory-short-term` | Completed ✅ |
| P8-2 · Long-term customer memory | `feature/memory-long-term` | Completed ✅ |
| P8-3 · Recall and record service | `feature/memory-service` | Completed ✅ |

---

## Phase 9 — Specialist agents

> Depends on: Phases 5, 6, 7, and 8. Parallel with: nothing required inside the phase after P9-1.
> Merge order: P9-1 first. P9-2 through P9-8 in parallel after it. Each agent branch carries its own test.

| Task | Branch | Status |
|------|--------|--------|
| P9-1 · Workflow schemas and fake LLM | `feature/workflow-schemas-fake-llm` | Completed ✅ |
| P9-2 · Supervisor agent | `feature/agent-supervisor` | Completed ✅ |
| P9-3 · Customer agent | `feature/agent-customer` | Completed ✅ |
| P9-4 · Knowledge agent | `feature/agent-knowledge` | Completed ✅ |
| P9-5 · Troubleshooting agent | `feature/agent-troubleshooting` | Completed ✅ |
| P9-6 · Resolution agent | `feature/agent-resolution` | Completed ✅ |
| P9-7 · Escalation agent | `feature/agent-escalation` | Completed ✅ |
| P9-8 · Eval case dataset | `feature/agent-eval-cases` | Completed ✅ |

---

## Phase 10 — Workflow graph and trace

> Depends on: Phase 9. Unblocks: Phase 11.
> Merge order: P10-1 first. P10-2, P10-3, P10-4, and P10-6 in parallel. P10-5 last (it wires the nodes).

| Task | Branch | Status |
|------|--------|--------|
| P10-1 · Support state and checkpointer | `feature/graph-state-checkpointer` | Completed ✅ |
| P10-2 · Supervisor graph nodes | `feature/graph-nodes-supervisor` | Completed ✅ |
| P10-3 · Investigate graph nodes | `feature/graph-nodes-investigate` | Completed ✅ |
| P10-4 · Resolution and risk nodes | `feature/graph-nodes-resolution` | Completed ✅ |
| P10-5 · Graph wiring and run API | `feature/graph-run-api` | Completed ✅ |
| P10-6 · Workflow tracer and events API | `feature/workflow-tracer-events` | Completed ✅ |

---

## Phase 11 — Approval and escalation

> Depends on: P6-3 and Phase 10. Unblocks: the ticket action screen and `make demo`.
> Merge order: P11-1 and P11-3 in parallel. P11-2 after P11-1. P11-4 after P11-1 and P11-3. P11-5 last.

| Task | Branch | Status |
|------|--------|--------|
| P11-1 · Human approval interrupt | `feature/workflow-human-approval` | Completed ✅ |
| P11-2 · Approval decide and resume API | `feature/api-approvals-resume` | Completed ✅ |
| P11-3 · Escalation routing | `feature/workflow-escalation-routing` | Completed ✅ |
| P11-4 · Execute resolution on the shared tool path | `feature/workflow-execute-resolution` | Completed ✅ |
| P11-5 · Demo script for CD-1002 and CD-1005 | `feature/demo-approval-escalation` | Completed ✅ |

---

## Phase 12 — Console shell

> Depends on: P4-1 and P3-2. Parallel with: Phases 5 through 11.
> Merge order: P12-1 and P12-2 in parallel. P12-3 after both. P12-4 after P12-3.

| Task | Branch | Status |
|------|--------|--------|
| P12-1 · Next.js app shell and navigation | `feature/frontend-app-shell` | Completed ✅ |
| P12-2 · Typed API client | `feature/frontend-api-client` | Completed ✅ |
| P12-3 · Login and role-aware layout | `feature/frontend-auth-layout` | Completed ✅ |
| P12-4 · Read-only list pages | `feature/frontend-read-pages` | Completed ✅ |

---

## Phase 13 — Ticket workflow screen

> Depends on: Phase 11 and Phase 12. This is the only UI phase that waits on the graph.
> Merge order: P13-1 first. P13-2 and P13-3 in parallel after it. P13-4 after both.

| Task | Branch | Status |
|------|--------|--------|
| P13-1 · Ticket detail layout | `feature/frontend-ticket-layout` | Completed ✅ |
| P13-2 · Workflow steps and polling | `feature/frontend-workflow-panel` | Completed ✅ |
| P13-3 · Approve, reject, reply, and escalate actions | `feature/frontend-ticket-actions` | Completed ✅ |
| P13-4 · Frontend unit tests | `feature/frontend-unit-tests` | Completed ✅ |

---

## Phase 14 — Evaluation and delivery

> Depends on: Phase 11 for the eval suite and the demo. Image and Terraform files do not import the graph.
> Merge order: P14-1 after Phase 11. P14-2, P14-3, and P14-4 in parallel once the app boots. P14-5 after P14-2 and P14-3.

| Task | Branch | Status |
|------|--------|--------|
| P14-1 · Evaluation thresholds | `feature/eval-thresholds` | Completed ✅ |
| P14-2 · Backend and frontend Dockerfiles | `feature/docker-images` | Completed ✅ |
| P14-3 · Compose stack | `feature/docker-compose` | Completed ✅ |
| P14-4 · Terraform and CI scaffolds | `feature/delivery-terraform-ci` | Completed ✅ |
| P14-5 · Deployment hygiene tests | `feature/deployment-hygiene-tests` | Completed ✅ |

---

## Dependency overview

```text
P1 Runtime
  └─► P2 Data
        ├─► P3 Identity ─► P4 Support API ─► P12 Console shell ─┐
        ├─► P5 Knowledge ─────────────────────────────────────┐ │
        ├─► P6 Tools ─────────────────────────────────────────┤ │
        └─► P7 Guardrails ─► P8 Memory ───────────────────────┤ │
                              │                               │ │
                              └─► P9 Specialists ◄────────────┘ │
                                    └─► P10 Graph                │
                                          └─► P11 Approval       │
                                                └─► P13 Ticket UI ◄┘
                                                      └─► P14 Eval and delivery
```

Phases 4, 5, 6, and 7 start together once Phase 2 (and Phase 3, for Phase 4 only) has merged. Phase 12 starts when the API contract exists and does not wait for agents. Phase 13 is the join of the console shell and the approval workflow.

---

## Map to `PLAN_PHASE.md`

| This file | Spec phase in `PLAN_PHASE.md` |
|-----------|-------------------------------|
| Phase 1 | Phase 1 Runtime skeleton |
| Phase 2 | Phase 2 Persistence and demo data |
| Phase 3 | Phase 3 Identity and request guards |
| Phase 4 | Phase 4 Support API |
| Phase 5 | Phase 5 Knowledge pipeline |
| Phase 6 | Phase 6 Tools and policy |
| Phase 7 | Phase 7 Rules and guardrails |
| Phase 8 | Phase 11 Memory (pulled forward of the graph) |
| Phase 9 | Phase 8 Specialist agents |
| Phase 10 | Phase 9 Workflow graph and trace |
| Phase 11 | Phase 10 Approval and escalation |
| Phases 12 and 13 | Phase 12 Agent console |
| Phase 14 | Phase 13 Evaluation and delivery |

---

## Progress summary

| Phase | Name | Tasks | Completed |
|-------|------|-------|-----------|
| 1 | Runtime skeleton | 4 | 4 |
| 2 | Persistence and demo data | 4 | 4 |
| 3 | Identity and request guards | 4 | 4 |
| 4 | Support API | 3 | 3 |
| 5 | Knowledge pipeline | 4 | 4 |
| 6 | Tools and mocks | 4 | 4 |
| 7 | Rules and guardrails | 4 | 4 |
| 8 | Memory | 3 | 3 |
| 9 | Specialist agents | 8 | 8 |
| 10 | Workflow graph and trace | 6 | 6 |
| 11 | Approval and escalation | 5 | 5 |
| 12 | Console shell | 4 | 4 |
| 13 | Ticket workflow screen | 4 | 4 |
| 14 | Evaluation and delivery | 5 | 5 |
| **Total** | | **62** | **62** |
