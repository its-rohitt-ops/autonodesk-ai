# Phase 11 — Approval and Escalation: Interview Q&A

**Comprehensive interview questions and answers for Phase 11.**

---

## High-level design

### Q1: What is the approval gate and why is it needed?

**A:** The approval gate is a pause point in the workflow where the system stops and asks a human support agent for permission before taking a risky action (like issuing a refund). It's needed because:

- The AI might be wrong about the refund amount or eligibility.
- Financial actions require human review for compliance and audit.
- It builds trust: support agents see exactly what the AI decided and can override it.

### Q2: What is escalation and when does it happen?

**A:** Escalation is the handoff of a ticket from the AI to a human team. It happens when:

- The risk is **high** (security breach, data loss, policy violation).
- A human **rejects** an approval request (the AI's plan was wrong).
- The system isn't sure how to proceed (no matching KB article, no clear diagnosis).

Escalation means the ticket disappears from the automated queue and appears in a human team's queue (e.g., "security-escalations").

### Q3: How does the workflow pause and resume?

**A:** The workflow uses **LangGraph's `interrupt()`** function. When a node (like `human_approval`) calls `interrupt()`, the graph stops, stores its full state in a **checkpointer** (SQLite or Postgres), and returns control to the caller. Later, when a human approves or rejects, the system calls `resume_workflow(thread_id, Command(resume=decision))`, which loads the state from the checkpointer and continues the graph from where it paused.

### Q4: What are the three outcome paths after `risk_check`?

**A:**

1. **Low risk** → `execute_resolution` → automatic fix, no human needed.
2. **Medium risk + approval required** → `human_approval` → pause, wait for human, then execute.
3. **High risk** → `escalation` → hand off to a human team immediately.

### Q5: How does `execute_resolution` know whether a tool was approved?

**A:** The `human_approval` node sets a flag `_approved=True` in the state when the human approves. The `execute_resolution` node reads `state.get("_approved", False)` and passes `approved=approved` to `ToolRegistry.execute()`. The registry enforces the policy: `create_refund_request` requires `approved=True`; `update_ticket` doesn't. The `execute_resolution` node never self-grants approval.

---

## Implementation details

### Q6: What is the checkpointer and where does it store data?

**A:** The checkpointer is a LangGraph component that stores the graph's intermediate state. In demo mode, it's a SQLite file (`data/checkpoints.db`). In cloud mode, it's a Postgres table. It stores the full `SupportState` dict (all nodes' outputs, the ticket text, the risk assessment, etc.) keyed by `thread_id` (the workflow UUID).

### Q7: What happens when the graph pauses at `interrupt()`?

**A:** When `interrupt()` fires inside a node:

1. The node stops executing.
2. The graph saves its state to the checkpointer.
3. `ainvoke` returns a dict with a `__interrupt__` key containing `Interrupt` objects.
4. The `workflow_service._finalise` function detects the `__interrupt__` key and marks the run as `waiting_on_approval` (not `completed`).
5. The ticket status becomes `waiting_on_approval`.

### Q8: How does the approval API work?

**A:** The approval API (`POST /approvals/{id}/approve` or `POST /approvals/{id}/reject`) does three things:

1. Validates the approval request exists and is pending.
2. Marks the request as decided (approved or rejected) in the database.
3. Triggers `resume_workflow_background(run_id, ticket_id, decision)` on a threadpool.

The API returns immediately with `200 {"detail": "approved"}`. The UI polls `GET /tickets/{id}/workflow` to see the updated status.

### Q9: What is `resume_workflow` and how does it work?

**A:** `resume_workflow(thread_id, decision)` is a function in `agents/graph.py` that:

1. Opens the checkpointer (SQLite or Postgres).
2. Calls `graph.ainvoke(Command(resume=decision), config=thread_config(thread_id))`.
3. The `Command(resume=...)` tells LangGraph to restore the state from the checkpointer and continue from where it paused.
4. The graph runs to completion (or pauses again at another `interrupt()`).

### Q10: Why does `resume_workflow_background` never raise?

**A:** It never raises because it runs on a **background threadpool** (not in the request handler). If it raised, the error would crash the background worker or be swallowed silently. Instead, it catches all exceptions, logs them, and marks the run as `error` in the database. The UI sees the error on the next poll. This matches the pattern of `run_workflow_background`.

---

## Routing and branching

### Q11: How does `route_after_risk` decide which path to take?

**A:** It checks `state["plan"].approval_required` first (whether the plan has gated actions like a refund), then `state["risk"].risk`:

- `high` + `approval_required=True` → `human_approval` (pause — the gated action needs a human sign-off).
- `high` + `approval_required=False` → `escalation` (policy/security cases with no gated action to approve).
- `medium` + `approval_required=True` → `human_approval`.
- `medium` + `approval_required=False` → `execute_resolution`.
- `low` → `execute_resolution`.

The key insight: if the plan has a gated action, the ticket *always* pauses for a human, no matter the risk level. Escalation only happens when there is nothing to approve — the AI is handing the ticket to a human team because policy says so (security, data loss, disputes), not because of a pending refund.

### Q12: How does `route_after_approval` decide?

**A:** It reads the `decision` from the `Command(resume=decision)` that resumed the graph:

- `approved` → `execute_resolution`.
- `rejected` (or anything else) → `escalation`.

### Q13: What happens if the graph pauses at `human_approval` and the human never decides?

**A:** The run stays `waiting_on_approval` indefinitely. The ticket stays `waiting_on_approval` in the database. The support agent's dashboard shows the ticket with a "Review and approve" button. If the human doesn't act within 24 hours (for example), an alert or reminder is sent (not implemented in Phase 11 — that's a future enhancement).

### Q14: Can the workflow pause multiple times?

**A:** Yes. Every node can call `interrupt()`. In Phase 11, only `human_approval` calls it, but future phases might add pauses at other points (e.g., "ask the customer for more information").

---

## Data model

### Q15: What is an `approval_requests` row?

**A:** A row in the `approval_requests` table that records:

- `id` (UUID) — the approval request ID.
- `run_id` — the workflow run that created it.
- `ticket_id` — the ticket it's for.
- `customer_id` — the customer.
- `action` — what the AI wants to do (e.g., "create_refund_request").
- `payload` — the parameters (e.g., `{"amount": 120.0, "reason": "overcharged"}`).
- `status` — `pending`, `approved`, or `rejected`.
- `decided_by` — the UUID of the human who decided.
- `note` — the human's comment (e.g., "Confirmed the refund is legitimate").

### Q16: What is an `escalations` row?

**A:** A row in the `escalations` table that records:

- `id` (UUID) — the escalation ID.
- `run_id` — the workflow run.
- `ticket_id` — the ticket.
- `customer_id` — the customer.
- `team` — the human team it was assigned to (e.g., "security-escalations").
- `reason` — why it was escalated (e.g., "High risk — security breach").
- `created_at` — timestamp.

### Q17: What is a `customer_memory` note?

**A:** A row in the `customer_memory` table that stores a short note about the customer's history:

- `customer_id` — the customer.
- `kind` — `past_issue`, `troubleshooting`, or `note`.
- `content` — the note text (e.g., "On 2026-12-22, we issued a refund for ticket CD-1002").
- `ticket_id` — the ticket it's related to (for deduplication).
- `created_at` — timestamp.

Notes are deduplicated by `(kind, ticket_id)` — if the same ticket writes a note twice, only one is kept.

---

## Tool policy

### Q18: What tools require approval?

**A:** `create_refund_request` requires `approved=True`. Other tools like `update_ticket` and `reset_demo_setting` don't require approval (they're low-risk). The policy is enforced by `ToolPolicy` in `backend/app/tools/policy.py`.

### Q19: Can the AI bypass the approval gate?

**A:** No. The `execute_resolution` node reads `_approved` from the state (set by `human_approval` on resume). It never sets `_approved=True` itself. The `ToolRegistry.execute()` function checks the policy and refuses to run gated tools unless `approved=True`.

### Q20: What happens if the AI plans an action but the human rejects it?

**A:** The graph routes to `escalation`. The ticket is handed to a human team for a second opinion. The human team sees the AI's plan, the human's rejection note, and decides what to do.

---

## Testing

### Q21: How do you test the approval gate?

**A:** The test suite uses a **fake LLM** (`LLM_PROVIDER=fake`) that returns deterministic responses. The test:

1. Seeds a ticket with refund language.
2. Runs the workflow (it pauses at `human_approval`).
3. Checks the run status is `waiting_on_approval`.
4. Calls `resume_workflow(thread_id, "approve")` to resume.
5. Checks the run status is `completed` and the ticket is `resolved`.

### Q22: How do you test the escalation path?

**A:** The test seeds a ticket with security language (e.g., "suspicious logins, possible breach"). The workflow classifies it as `security` with high risk and routes to `escalation`. The test checks:

- The ticket status is `escalated`.
- An `escalations` row exists with `team="security-escalations"`.

### Q23: What is the `queued_run` fixture?

**A:** It's a pytest fixture that creates a ticket, marks it `new`, and creates a `WorkflowRun` row with status `queued`. The test then calls `run_workflow_background(run_id, ticket_id, ...)` to execute the graph.

---

## Demo and production

### Q24: What does the demo script do?

**A:** The demo script (`scripts/demo_phase11.py`) runs two tickets end-to-end:

1. **CD-1002 (refund):** Starts the workflow, waits for it to pause at `human_approval`, finds the approval request, approves it, waits for the resumed workflow to complete.
2. **CD-1005 (security breach):** Starts the workflow, waits for it to escalate, checks the ticket status is `escalated`.

### Q25: How does this scale to thousands of tickets?

**A:** The system is stateless (FastAPI instances don't hold state). The checkpointer (Postgres) is the shared state store. Multiple FastAPI instances can run in parallel behind a load balancer. When a ticket pauses, any instance can resume it (they all read the same checkpointer). The bottleneck is the database (Postgres), which scales horizontally with read replicas and partitioning.

### Q26: What if the checkpointer database goes down?

**A:** The graph can't pause or resume. New runs fail with an error. Existing paused runs stay paused until the checkpointer is restored. This is why the checkpointer is on a **durable** database (Postgres with backups), not an in-memory store.

---

## Security and compliance

### Q27: How do you prevent the AI from issuing unlimited refunds?

**A:** The `ToolPolicy` enforces a **per-ticket, per-run** approval requirement. Every refund requires a human approval request. The human sees the amount, the reason, and the customer's history. The AI can't issue two refunds for the same ticket without two separate approvals.

### Q28: How do you audit every decision?

**A:** Every state-changing request is logged in the `audit_logs` table (Phase 3). Every approval request, escalation, and memory note is stored in the database. An auditor can query:

- All refunds issued last week (`resolution_actions` where `action="create_refund_request"` and `approved=True`).
- All escalations by team (`escalations` where `team="security-escalations"`).
- All approval requests by customer (`approval_requests` where `customer_id=...`).

### Q29: What if the AI is wrong about the refund amount?

**A:** The human agent reviews the request, sees the amount and the reasoning, and clicks **Reject** if it's wrong. The ticket is escalated to a human team for a second opinion. The AI never self-grants approval.

---

## Future enhancements

### Q30: What could be added in a future phase?

**A:**

- **Auto-approve low-risk refunds:** If the amount is < $10 and the customer has a good history, skip the approval gate.
- **Approval timeout alerts:** If a human doesn't decide within 24 hours, send a reminder.
- **Bulk approval:** Approve 10 refund requests at once (for a batch of tickets).
- **Approval analytics:** Track approval rate, rejection rate, average time-to-decision.

---

## Summary

Phase 11 added the **approval gate** (pause, ask, resume) and **escalation path** (hand off to a human team). The system now supports long-running workflows that pause for minutes or hours, resume when a human decides, and stay durable across restarts. Every decision is logged, auditable, and safe.