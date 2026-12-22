# Phase 11 — Approval and Escalation: System Design Evolution

## Starting point: Phase 10 completion

Phase 10 wired the 9-node linear workflow (`understand → classify → customer → knowledge → troubleshoot → resolution_planning → risk_check → execute_resolution → ticket_summary`). Every ticket ran all 9 nodes to the end — risk was scored but never changed the route.

---

## P11-1 · Human approval interrupt

**Goal:** Let the workflow pause and wait for a human decision.

```mermaid
graph LR
    A[understand_ticket] --> B[classify_severity]
    B --> C[customer_context]
    C --> D[knowledge_retrieval]
    D --> E[troubleshooting]
    E --> F[resolution_planning]
    F --> G[risk_check]
    G --> H[execute_resolution]
    H --> I[ticket_summary]
    I --> J[memory_update]
    J --> K[END]
```

*Before P11-1: all nodes linear, no pause point.*

**Design change:** Introduced `interrupt()` from LangGraph. When `human_approval` runs, it calls `interrupt()` which pauses the graph, stores state in the checkpointer, and returns a control signal to the caller.

```mermaid
graph LR
    A[...] --> G[risk_check]
    G -->|medium risk + approval| HA[human_approval]
    HA -->|interrupt| PAUSED((paused))
    HA -->|resume| ER[execute_resolution]
```

*P11-1: `human_approval` pauses via `interrupt()`, resumes via `Command(resume=...)`.*

---

## P11-2 · Approval decide and resume API

**Goal:** Expose `POST /approvals/{id}/approve` and `POST /approvals/{id}/reject` so a human can decide.

```mermaid
sequenceDiagram
    participant UI as Support Agent UI
    participant API as FastAPI
    participant Svc as ApprovalService
    participant WF as WorkflowService
    participant Graph as LangGraph

    UI->>API: POST /approvals/{id}/approve
    API->>Svc: decide(approval_id, approved=True)
    Svc->>WF: resume_workflow_background(run_id, ticket_id, "approve")
    WF->>Graph: resume_workflow(thread_id, Command(resume="approve"))
    Graph->>Graph: human_approval resumes, sets _approved=True
    Graph->>Graph: execute_resolution → ticket_summary → memory_update → END
    WF->>API: run status = completed
    API->>UI: 200 {"detail": "approved"}
```

*P11-2: the approval API triggers `resume_workflow_background`, which resumes the paused graph.*

**Design rules:**

- `approval_service.decide()` validates the request is pending and the run is paused, marks the request decided, then calls `resume_workflow_background` (never raises — errors are logged).
- `resume_workflow` uses `Command(resume=decision)` to resume the checkpointer.

---

## P11-3 · Escalation routing

**Goal:** Route high-risk tickets with approval-required actions to `human_approval` (pause and wait); route high-risk tickets without approval needs to `escalation`; route medium-risk + approval-required tickets to `human_approval`.

```mermaid
graph TD
    RC[risk_check] -->|high risk + approval_required| HA[human_approval]
    RC -->|high risk, no approval| ES[escalation]
    RC -->|medium risk + approval_required| HA
    RC -->|medium risk, no approval| ER
    RC -->|low risk| ER
    HA -->|approved| ER[execute_resolution]
    HA -->|rejected| ES
    HA -->|interrupt| PAUSED((waiting_on_approval))
    ES --> END
    ER --> TS[ticket_summary]
    TS --> MU[memory_update]
    MU --> END
```

*P11-3: the full routing graph. `route_after_risk` checks `approval_required` first: if the plan has gated actions, the ticket pauses for human approval regardless of risk level; only if no approval is needed does high risk route to escalation.*

**Design change:** Added `route_after_risk()` conditional edge function. It reads `state["plan"].approval_required` first, then `state["risk"].risk`:

- `high` + `approval_required` → `human_approval` (pause for gate)
- `high`, no `approval_required` → `escalation` (policy/security cases)
- `medium` + `approval_required` → `human_approval`
- else → `execute_resolution`

And `route_after_approval()`:

- `approved` → `execute_resolution`
- else → `escalation`

---

## P11-4 · Execute resolution on the shared tool path

**Goal:** `execute_resolution` runs gated tools only when `_approved=True` (set by `human_approval` on resume).

**Design change:** `execute_resolution` now reads `state.get("_approved", False)` and passes `approved=approved` to `registry.execute()`. The tool registry enforces the policy: `create_refund_request` requires `approved=True`; `update_ticket` and `reset_demo_setting` don't.

```mermaid
graph LR
    HA[human_approval] -->|resume with approved=True| ER[execute_resolution]
    ER --> TR[ToolRegistry.execute]
    TR -->|approved=True| OK[run gated tools]
    TR -->|approved=False| SKIP[skip gated tools]
```

*P11-4: `_approved` flag controls which tools run. The registry enforces the policy — `execute_resolution` never self-grants approval.*

---

## Final architecture (end of Phase 11)

```mermaid
graph TD
    START((START)) --> UT[understand_ticket]
    UT --> CS[classify_severity]
    CS --> CC[customer_context]
    CC --> KR[knowledge_retrieval]
    KR --> TS[troubleshooting]
    TS --> RP[resolution_planning]
    RP --> RC[risk_check]
    RC -->|low| ER[execute_resolution]
    RC -->|medium + approval| HA[human_approval]
    RC -->|high + approval| HA
    RC -->|high, no approval| ES[escalation]
    HA -->|interrupt| PAUSED((paused))
    HA -->|approved| ER
    HA -->|rejected| ES
    ES --> END
    ER --> TSM[ticket_summary]
    TSM --> MU[memory_update]
    MU --> END
```

**12 nodes, 3 conditional edges, 2 pause/resume paths, 1 terminal escalation path.**

---

## Summary of design evolution

| Subtask | What changed | Why |
|---------|-------------|-----|
| P11-1 | Added `interrupt()` in `human_approval`, `Command(resume=...)` in `resume_workflow` | Let the workflow pause and wait for a human |
| P11-2 | Added `POST /approvals/{id}/approve` and `POST /approvals/{id}/reject` APIs | Expose the approval decision to the UI |
| P11-3 | Added `route_after_risk()` and `route_after_approval()` conditional edges | Route by risk + approval: high+approval→human_approval, high no-approval→escalation, medium+approval→human_approval, else→execute |
| P11-4 | `execute_resolution` reads `_approved` flag and passes it to `ToolRegistry.execute()` | Gated tools run only when approved; never self-grant |
| P11-5 | Added `scripts/demo_phase11.py` | Demonstrate the two paths end-to-end (refund approval + security escalation) |

**The system now has three outcome paths:** automatic resolution, human-approved resolution, and human escalation. Every path is logged, auditable, and safe.