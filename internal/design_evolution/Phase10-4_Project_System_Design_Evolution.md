# Phase 10-4: Project System Design Evolution — Resolution and Risk Graph Nodes

## Phase Entry Point: After Phase 10-3 (Investigate Graph Nodes)

When Phase 10-4 began, the project had:
- A `SupportState` whose investigate slices (`customer_context`, `knowledge`,
  `diagnosis`) were written by the P10-3 nodes, but whose resolve slices (`plan`,
  `risk`) were declared and never written
- The three investigate nodes completing the first two thirds of the route
- Two specialists already built in Phase 9 — `ResolutionAgent` (plans the reply and
  the actions) and `EscalationAgent` (scores risk deterministically)
- The Phase 6 tool registry and `ToolPolicy` with its approval gate, exercised only
  by read-only tools so far
- An empty `resolution_actions` table — the entity existed, nothing wrote to it

The resolve nodes were the next link: functions that read what the investigate stage
committed, ask the specialists, record the plan to the database, and push every
action through the approval gate with `approved=False` — completing the decision
stage while keeping the F9 guarantee (human approval for anything consequential).

---

## Design Iteration 1: One "Resolve" Function That Does Everything

### What we started with

The most direct approach was a single function that planned, scored, recorded and
executed in one go:

```python
async def resolve(state: SupportState) -> dict:
    plan = await ResolutionAgent().run(...)
    risk = await EscalationAgent().risk_check(...)
    record_actions(plan)
    for action in plan.actions:
        await registry.execute(action.tool, action.args, approved=False)
    return {"plan": plan, "risk": risk, "completed_nodes": ["resolve"]}
```

```mermaid
flowchart LR
    A[Ticket + diagnosis<br/>from investigate nodes] --> B[resolve(state)]
    B --> C["Plan → score risk →<br/>record actions → execute<br/>(all in one function)"]
    C --> D[Return everything at once]
```

### Problems with this design

1. **The risk score would arrive after execution** — in one function the actions run
   before anyone reads the risk; the routing decision (Phase 11) needs the score
   *before* the consequential actions are attempted
2. **No checkpoint granularity** — the checkpointer resumes at node boundaries; one
   giant node means a crash during execution redoes the planning LLM call
3. **No human-approval boundary in the shape of the code** — recording and executing
   in the same breath hides the F9 guarantee; the approval queue (`resolution_actions`
   rows) must exist *before* the gate is reached, as its own step
4. **One test surface** — a failing test cannot say whether planning, scoring,
   recording or the gate broke

---

## Design Iteration 2: Three Nodes, Execute Grants Approval When the Plan Says So

### The first refinement

Splitting into three nodes was obvious. The first version let `execute_resolution`
trust the plan's own `approval_required` flag and pass it through to the registry:

```python
async def execute_resolution(state) -> dict:
    for action in state["plan"].actions:
        await registry.execute(
            action.tool, action.args, approved=action.approval_required
        )
```

```mermaid
flowchart LR
    P[resolution_planning] --> R[risk_check] --> E[execute_resolution]
    E -- "approved = action.approval_required<br/>(trusts the plan)" --> REG[ToolRegistry]
```

### Problems with this design

1. **The node could grant its own approval** — if the plan's flag were ever wrong
   (a bug, a tampered state, a future model-written flag), the node would wave a
   refund through; the F9 guarantee must not depend on data the node itself reads
2. **No record before the gate** — executing without first writing the
   `resolution_actions` rows means an approved action has nothing to approve from;
   Phase 11's `human_approval` node needs those rows to exist
3. **Errors vanish** — a refused action looked identical to a failed one, so the
   audit trail ("this was refused *because* it needs approval") was lost
4. **The bookkeeping action broke the tool contract** — the plan's `update_ticket`
   args carry a `note`, which the tool does not accept; without a skip rule the run
   would report a phantom failure on every ticket

---

## Design Iteration 3: Record First, Execute With `approved=False` (the chosen approach)

### The key insight

The node's job is to *offer* actions to the gate, never to decide them. Every action
is recorded first (so a human has something to approve), then executed with
`approved=False` — the gate itself decides what runs:

```python
async def execute_resolution(state) -> dict:
    # 1. Record — one resolution_actions row per planned action, one commit
    _record_actions(ticket_id, actions)
    # 2. Execute — the gate decides; this node never grants approval
    for action in actions:
        result = await registry.execute(tool, args, approved=False)
        if not result.ok:
            errors.append(f"{tool}: {result.error}")
```

```mermaid
flowchart TB
    P["resolution_planning<br/><i>ResolutionAgent → ResolutionPlan<br/>actions + policy-sourced approval flags → F8</i>"]
    R["risk_check<br/><i>EscalationAgent.risk_check → RiskAssessment<br/>deterministic score + reasons → F9</i>"]
    E["execute_resolution<br/><i>record rows → offer to gate<br/>approved=False always → F9</i>"]

    P -- "writes plan" --> R
    R -- "writes risk" --> E
    E -- "resolution_actions rows<br/>(status=planned)" --> DB[(resolution_actions)]
    E -- "approved=False" --> GATE[ToolRegistry gate]
    GATE -- "no approval needed<br/>update_ticket" --> OK[Executes]
    GATE -- "approval required<br/>refund / reset" --> REFUSED["Refused → errors entry<br/>row stays planned for Phase 11"]
```

### Why this design works better

| Concern | Trust-the-plan | Record + approved=False |
|---------|----------------|-------------------------|
| F9 guarantee | Depends on the plan's flag being right | Depends only on the gate — the node cannot grant approval even by bug |
| Human approval queue | Rows written after execution, if at all | Rows written first, all in one transaction — Phase 11 approves from them |
| Audit trail | Refusal and failure look alike | `errors` distinguishes "requires approval" from "tool failed" |
| Testability | One test cannot separate the steps | 21 tests assert each slice, the gate refusal, and the recording separately |

---

## Design Iteration 4: Pipeline Dependencies and the Degradation Map

### Refining the data flow

The three nodes form a pipeline where later nodes consume what earlier nodes
committed:

```mermaid
flowchart TD
    subgraph "Pipeline: each node reads the previous nodes' slices"
        P["resolution_planning<br/><i>reads subject/body, classification,<br/>severity, diagnosis, knowledge,<br/>customer_context</i>"]
        R["risk_check<br/><i>reads ticket text, severity,<br/>plan, classification</i>"]
        E["execute_resolution<br/><i>reads plan + ticket_id</i>"]

        P -- "writes plan" --> R
        R -- "writes risk" --> E
        E -- "writes resolution_actions rows<br/>+ errors (optional)" --> OUT[Route continues]
    end

    F2["classification (committed by P10-2)"] -.-> P
    F2 -.-> R
    F3["severity (committed by P10-2)"] -.-> P
    F3 -.-> R
    DIAG["diagnosis (committed by P10-3)"] -.-> P
    KN["knowledge (committed by P10-3)"] -.-> P
```

Key pipeline rules:

1. **`resolution_planning` reads the committed F2 category, never re-derives it** —
   an absent classification falls back to `Category.OTHER`, whose deterministic
   action table has *no* consequential tool, so the run plans the bookkeeping action
   alone instead of contradicting the answer the run already committed to.
2. **`risk_check` reads the `plan` as its approval input** — "any action needs
   approval" is one of its high-risk triggers; a run with no plan is still scored on
   severity and policy rules, so it can never be silently under-scored.
3. **`execute_resolution` reads only the `plan`** — it adds no judgement of its own;
   what runs is decided by the gate, not by the node.

### Degradation is data, not a crash

```mermaid
flowchart TD
    A[Node runs] --> B{What happened?}
    B -- "no classification" --> C["Category.OTHER →<br/>bookkeeping-only plan<br/>(no consequential tool)"]
    B -- "no evidence retrieved" --> D["reply = '' and<br/>grounded=False<br/>(N5: no invented citations)"]
    B -- "reply failed validation" --> E["reply blanked, plan flagged<br/>→ risk_check scores it high"]
    B -- "action needs approval" --> F["gate refuses → errors entry,<br/>row stays 'planned' for Phase 11"]
    B -- "DB write failed" --> G["errors entry —<br/>the route never dies on bookkeeping"]
    B -- "everything fine" --> H[Normal typed slice]

    C & D & E & F & G & H --> I["Node always returns a partial dict:<br/>slice + completed_nodes + current_node<br/>(+ errors only when something failed)"]
```

The only thing that can still stop a run is an unexpected exception escaping a
specialist or the database driver — deliberately *not* swallowed, so genuine bugs
stay visible.

---

## Design Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Approval authority | The gate decides; the node always passes `approved=False` | F9 must not depend on the plan's flag being right — a bug or tampered state cannot wave money through |
| Recording order | `resolution_actions` rows written *before* execution, one transaction | Phase 11's `human_approval` approves from these rows; all present or all absent |
| Risk node role | Score + reasons, never routes | Routing is the graph's job (Phase 11); the score must be visible and auditable first |
| F2 category | Read from state, fall back to `Category.OTHER` | Never re-derive or contradict the committed classification; `other` has no consequential tool, so a missing classification plans less, not differently |
| Ungrounded reply | Empty string + `grounded=False` | An invented citation is worse than no reply (N5); the human still sees notes and plan |
| Reply validation | `validate_customer_output` before the plan leaves the node | Unvalidated or secret-leaking text is blanked and flagged for the risk gate (N5, Phase 7) |
| Bookkeeping action | `update_ticket` always rides along; skipped when its args carry no writable field | The run records its outcome; a `note`-only arg set the tool cannot use is not a failure — the row is already recorded |
| Errors shape | `errors` key present only when something failed | A clean run returns exactly the two reducer keys; the frontend and tests can distinguish "no errors" from "empty list" |
| DB failure handling | Caught → `errors` entry, never a crash | A bookkeeping write must not kill the route; the gate path still runs |

---

## Final Architecture: What We Delivered

```mermaid
flowchart TB
    subgraph "Phase 10-2/10-3 (upstream)"
        S1[understand_ticket] --> S2[classify_severity]
        I1[customer_context] --> I2[knowledge_retrieval] --> I3[troubleshooting]
    end

    subgraph "Phase 10-4: Resolution and Risk Nodes"
        direction LR
        N1["resolution_planning<br/><i>ResolutionAgent<br/>reply + actions<br/>approval from policy → F8</i>"]
        N2["risk_check<br/><i>EscalationAgent.risk_check<br/>deterministic score<br/>+ reasons → F9</i>"]
        N3["execute_resolution<br/><i>record rows + gate with<br/>approved=False → F8/F9</i>"]

        N1 --> N2 --> N3
    end

    I3 --> N1

    subgraph "Supporting files"
        Node["agents/nodes/resolution.py<br/>3 node ids + 3 node functions<br/>+ _record_actions/_done/_usage_of"]
        Spec["agents/specialists/<br/>resolution.py · escalation.py"]
        Pol["backend/app/tools/policy.py<br/>ToolPolicy (approval flags)"]
        Trace["agents/nodes/tracing.py<br/>record_llm / record_tool_calls seam"]
        Tests["backend/tests/workflow/<br/>test_nodes_resolution.py<br/>21 integration tests"]
    end

    N1 -.-> Spec
    N2 -.-> Spec
    N1 -.-> Pol
    N3 -.-> Pol
    N3 -.-> Trace
    N3 --> DB[(resolution_actions<br/>status=planned)]
    N3 --> Next[Phase 10-5: Graph wiring<br/>Phase 11: human_approval]
```

### Key metrics

| Metric | Value |
|--------|-------|
| Lines of code (resolution.py) | 302 |
| Lines of tests (test_nodes_resolution.py) | 412 |
| Number of tests | 21 |
| LLM calls per resolve run | 1 (planning only; risk check and execution are deterministic) |
| Database writes per resolve run | 1 transaction (one `resolution_actions` row per planned action) |
| Approval decisions made by the node | 0 (the gate makes every one) |

---

## Lessons Learned

1. **The approval boundary must live in code the node cannot control** — passing
   `approved=action.approval_required` would have made the F9 guarantee depend on the
   plan's own data. Passing `approved=False` unconditionally means the gate is the
   only authority, and a bug in planning can never spend money.
2. **Record before you act** — the `resolution_actions` rows are the artefact a
   human approves from; writing them after execution (or not at all) would leave
   Phase 11 with nothing to approve. One transaction keeps the queue consistent.
3. **A refusal is not a failure** — the gate's "requires human approval" verdict is
   the system working as designed. Distinguishing it in `errors` (rather than
   crashing or silently dropping it) is what makes the audit trail useful.
4. **Deterministic scoring is the right tool for routing input** — the risk score is
   computed from rules, not a model, so the same ticket always gets the same score
   and the same reasons. A model-scored risk would make the Phase 11 branch
   non-reproducible.
5. **Degrade toward *less*, never toward *different*** — a missing classification
   falls back to `Category.OTHER` (no consequential action) rather than guessing a
   category the run already committed to. The degraded plan is smaller, not wrong.

---

## Next Phase: P10-5 (Graph Wiring and Run API)

After P10-4, every node except `escalation`, `human_approval`, `ticket_summary`'s
route position and `memory_update` exists as a function with a typed slice. P10-5
wires them into the LangGraph definition (`agents/graph.py`), connects the run API
(`POST /tickets/{id}/run` → `workflow_service`), and makes the first end-to-end run
possible. Phase 11 then adds the branch that reads `risk` and the `human_approval`
node that approves from the `resolution_actions` rows this phase wrote.