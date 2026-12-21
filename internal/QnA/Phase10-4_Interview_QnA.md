# Phase 10-4: Interview Q&A — Resolution and Risk Graph Nodes

---

## 1. Big Picture

### Q: What did you build in Phase 10-4?

Three LangGraph nodes that turn an investigated ticket into a concrete, reviewable
resolution plan: `resolution_planning`, `risk_check`, and `execute_resolution`. They
are the decision stage of the pipeline — the first two thirds (understand, classify,
investigate) were already built.

### Q: Why three nodes instead of one?

Each node owns one slice of `SupportState` and one failure mode. A single "resolve"
function would have made the risk score arrive *after* execution, given the
checkpointer nothing to resume from mid-way, and hidden the approval boundary inside
one function. Three nodes give three checkpoint boundaries, three test surfaces, and
an explicit ordering: plan → score → execute.

### Q: What is the F9 guarantee and where does it live?

F9 is "consequential actions need human approval". It lives in the tool gate, not in
the node: `execute_resolution` always calls the registry with `approved=False`, so
`create_refund_request`, `reset_demo_setting` and the other approval-required tools
are refused by the policy. The node can never grant itself approval — not by bug,
not by a tampered state, not by a future model-written flag.

### Q: How is this different from the investigation nodes?

The investigate nodes gather information and write typed slices. The resolve nodes
*act* on it: they write to a second table (`resolution_actions`) and they call tools
that change state. That is why this phase needed the approval-gate discussion and
the transaction discussion — the earlier nodes were read-only with respect to
business data.

### Q: What is the pipeline contract?

Each node returns only the slice(s) it owns plus the two reducer keys
(`completed_nodes`, `current_node`), and an `errors` key only when something failed.
No node writes another node's slice, so the checkpointer can resume at any boundary
and the frontend can render partial runs.

---

## 2. Technical Design

### Q: Why does `resolution_planning` fall back to `Category.OTHER`?

Because the F2 category is already committed by `classify_severity`, and this node
must not contradict it. `other` has no consequential tool in the deterministic action
table, so a missing classification produces a *smaller* plan (bookkeeping only)
rather than a *different* one. Degrading toward less is safe; guessing a category is
not.

### Q: How is the approval flag on an action decided?

By `ToolPolicy.describe(tool, args).requires_approval` — copied into the
`PlannedAction` by `ResolutionAgent._approval`. The model never sets it. The model
proposes wording (summary, reply, notes); the policy layer decides permission.

### Q: What happens when no evidence was retrieved?

The drafted reply is left empty and `grounded` is set to `False`. The plan still
carries notes and actions. The reasoning: an invented citation sent to a customer is
worse than showing the human "no reply drafted". The ungrounded flag is also a
high-risk trigger for `risk_check`.

### Q: Why does `risk_check` not route?

Because routing is a graph decision (Phase 11) and it must be made from evidence,
not from a guess inside a node. The risk node produces a score (`low`/`medium`/`high`)
plus plain-language reasons, both written to state and to the run's events. The
branch that reads `risk` comes later, and it can be reasoned about, tested and
audited independently.

### Q: Is the risk score deterministic?

Yes — no LLM call. It is derived from the plan's approval flags, the policy
escalation rules, the severity, the injection scan and the grounding/validation
flags. The same ticket always gets the same score and the same reasons, which is what
makes the Phase 11 branch reproducible.

### Q: Why does `execute_resolution` copy `action.args`?

Because the state's plan is a committed slice that other nodes and the frontend still
read. The node injects the ticket id into a *copy* (`dict(action.args)`) with
`setdefault`, so it never mutates state and never overwrites a payload that already
carries its own id.

---

## 3. Error Handling and Resilience

### Q: What happens when the database write fails during recording?

One `errors` entry ("failed to record resolution actions") and the run continues to
the execution loop. The route must not die on a bookkeeping write. Only
`SQLAlchemyError` is caught — a genuine programming bug (wrong column, bad type)
still surfaces, deliberately.

### Q: What happens when the gate refuses an action?

That is success, not failure. The registry returns `ToolResult(ok=False)` with the
reason; the node records it as an `errors` entry and the `resolution_actions` row
stays `status="planned"`, waiting for a human in Phase 11. The audit trail
distinguishes "refused because it needs approval" from "the tool failed".

### Q: Why is there no `try/except` around the execution loop?

Because `ToolRegistry.execute` never raises — unknown tools, gate refusals and
tool-internal errors all come back as a `ToolResult`. The no-raise contract *is* the
error handling. A raise from a tool would be a bug in the tool and should surface as
one.

### Q: What if the plan is missing entirely?

Both downstream nodes still work. `risk_check` scores on severity, policy rules and
the injection scan even with no plan — so a run with no plan is never silently
under-scored. `execute_resolution` records nothing and attempts nothing, returning
its slices cleanly.

### Q: What is the one thing that can still stop a run?

An unexpected exception escaping a specialist or the database driver. That is
intentional: swallowed exceptions hide bugs, and a silently-wrong resolution plan is
worse than a failed run.

---

## 4. Data and Integration

### Q: What does `execute_resolution` write?

One `resolution_actions` row per planned action, in a single transaction: `ticket_id`,
`workflow_run_id`, the tool, `kind`, `detail`, `args` as JSON, and
`requires_approval` copied from the policy. Status is `"planned"` — the row a human
approves from in Phase 11.

### Q: Why one transaction for all the rows?

A partially-written approval queue is worse than none: a human approving *half* of a
refund plan is not a state the product can show. The rows are few and small, so the
transaction is cheap.

### Q: Why `status="planned"` and not something else?

Because the node is *offering* actions, not deciding them. Phase 11's approval flow
transitions the row when a human decides. The node has no authority to mark anything
approved or executed.

### Q: Does the ticket get updated?

Yes — through the gate. The `update_ticket` bookkeeping action needs no approval, so
it runs and updates the ticket's status/summary. Every other action stops at the
gate. If the bookkeeping action's args carry no writable field, the node skips it
rather than reporting a phantom failure.

### Q: What is the relationship to `approval_requests`?

`resolution_actions` is the queue of proposed actions. `approval_requests` (Phase 11)
is the artefact a human actually decides on. This phase writes the former; the next
phase creates the latter from it.

---

## 5. Testing and Quality

### Q: How did you test this?

21 integration tests in `backend/tests/workflow/test_nodes_resolution.py`, running
the nodes against a temporary SQLite file with the real repositories, the real
`ToolPolicy` and the real registry. No mocks of the gate — the refusal path is tested
against the actual policy.

### Q: What is the most important test?

The approval-gate refusal: a plan containing `create_refund_request` offered with
`approved=False` must come back refused, must leave a `requires_approval=True` row,
and must not crash the node. That test *is* the F9 guarantee.

### Q: How do you test the DB-failure path?

By patching the session factory so the insert raises `SQLAlchemyError`, then asserting
the node returns one `errors` entry and still returns its slices. The run must survive.

### Q: What about the determinism of the risk score?

Each trigger has its own test: approval-required action → high; escalation rule fired
→ high; critical severity → high; injection detected → high; ungrounded reply → high;
nothing → low. The reasons list is asserted, not just the score.

### Q: Did the full suite pass?

Yes — 876 tests passed, and ruff reported no findings on the three touched files.

---

## 6. Scalability and Performance

### Q: How many LLM calls does a resolve run make?

One — the planning call. `risk_check` and `execute_resolution` are pure Python plus
one DB transaction. So the decision stage adds roughly one model call and no queueing.

### Q: What is the latency profile?

Dominated by the planning LLM call. The gate check is a frozenset lookup (O(1)), the
insert is one transaction with at most two rows, and the execution is inline — no
background job, so a slow tool is visible in `workflow_events` rather than hidden.

### Q: How does this scale to many tickets?

Each run is independent: its own `workflow_run_id`, its own `thread_id`, its own rows.
Horizontal scaling is adding workers, not changing the design. The only shared
contention point is the database, and the write volume is tiny.

### Q: Why not queue the actions instead of executing inline?

Because the whole point is that the gate decides *now* and the human sees the result
*now*. A queue would add a second source of truth and hide the refusal. If execution
ever needs to be deferred, the `resolution_actions` rows are already the queue — the
worker would read them, not re-derive them.

---

## 7. Security and Guardrails

### Q: How do you guarantee the AI cannot spend money?

Structurally. `execute_resolution` hard-codes `approved=False`. The gate refuses
every tool in `APPROVAL_REQUIRED_TOOLS` under that flag. There is no code path in the
node that passes `True`, so the guarantee does not depend on any data the node reads.

### Q: What about prompt injection here?

The injection scan from Phase 7 runs on the ticket text, and a detected attempt is a
high-risk trigger for `risk_check`. The ticket text stays *data* throughout — it is
never interpreted as instructions by the planning prompt.

### Q: How do you keep secrets out of the plan?

The drafted reply passes through `validate_customer_output` before the plan leaves
the node. A reply that leaks a secret or violates policy is blanked and the plan is
flagged for the risk gate. Customer memory notes (Phase 11) get the same treatment
with secret scrubbing.

### Q: What is the audit trail?

Three layers: the `resolution_actions` rows (what was proposed and whether it needs
approval), `workflow_events` (every tool call, including refusals with `status="refused"`
and the reason), and the node's `errors` slice (what did not happen and why). All are
readable from `GET /tickets/{id}/events`.

### Q: Can a tampered checkpoint state wave a refund through?

No. Even if the stored `plan` were edited, the node still calls the gate with
`approved=False`, and the gate consults the policy — not the state. The state can
influence *which* tools are offered, never *whether* an approval-required one runs.

---

## 8. Future-Readiness

### Q: What comes next?

P10-5 wires these nodes into `agents/graph.py` and the run API so a full run executes
end to end. Phase 11 adds `human_approval` (the resume path that passes
`approved=True`), `escalation` (routing from the `risk` slice), `ticket_summary` and
`memory_update`.

### Q: How would you add a new consequential action?

Add the tool to the registry, mark it approval-required in `ToolPolicy`, and add it to
the deterministic action table in `ResolutionAgent`. The node needs no change — it
will record the row and offer it to the gate, and the gate will refuse it. That is
the design working: a new risky capability is safe by default.

### Q: How would you make the risk score model-based?

You would not, for routing. A model-scored risk would make the Phase 11 branch
non-reproducible and would re-introduce the "AI decides about money" problem this
phase closed. If a model contributed, it would be an *input* to the deterministic
rules (like the injection scan), never the scorer.

### Q: What if the business later allows auto-refunds?

The change is one policy entry plus an explicit approval source — not a change to the
node. The node stays `approved=False`; the policy or the approval service would carry
the new authority. The boundary stays where it is: in the gate.

### Q: What is the single most important thing this phase delivers?

The company's promise — "AI never moves money on its own" — is enforced in code, in a
place a bug cannot reach, rather than written in a policy document.