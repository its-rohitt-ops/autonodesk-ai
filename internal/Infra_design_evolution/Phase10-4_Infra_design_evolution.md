# Phase 10-4: Infrastructure Design Evolution — Resolution and Risk Nodes

## Starting Point: Infrastructure at the End of Phase 10-3

When Phase 10-3 finished, the infrastructure was already fully in place:

- **PostgreSQL (or SQLite in demo)** with SQLAlchemy 2 — the `resolution_actions` table
  existed (entity + `schema.sql` + `0001_baseline_schema.sql`) but nothing wrote to it
- **Redis / fakeredis** — short-term memory and rate limiting
- **In-memory vector store** — knowledge retrieval
- **LLM provider factory** — `fake` (offline, `DEMO_MODE`) and real providers
- **LangGraph checkpointer** — SQLite `./data/checkpoints.db`, one row per node boundary
- **LangSmith tracing seam** — `record_llm` / `record_tool_calls`, inert when unconfigured
- **The Phase 6 tool registry** — `ToolPolicy` + `ToolRegistry.execute` with the
  approval gate, never yet called with a consequential tool from a node

What Phase 10-4 *added* to the infrastructure was small but significant: the first
node to write a second table (`resolution_actions`), the first node to call the
registry's write tools, and the first node whose "failure" is a *refusal* rather than
an exception. The infrastructure work was therefore about **safe bookkeeping under a
gate**, not about new services.

---

## Evolution 1: The Two-Write-Per-Run Problem

### What changed

`execute_resolution` is the first node that writes to a table other than the
checkpointer's. Two writes now happen per resolve run:

1. **`resolution_actions` rows** — one per planned action, one transaction
2. **The ticket itself** — via the `update_ticket` tool the gate lets through

```mermaid
sequenceDiagram
    autonumber
    participant N as execute_resolution
    participant R as ResolutionActionRepository
    participant DB as resolution_actions table
    participant REG as ToolRegistry
    participant T as update_ticket tool
    participant TBL as tickets table

    N->>R: bulk insert one row per action
    R->>DB: one transaction (all rows or none)
    DB-->>R: committed
    N->>REG: execute(tool, args, approved=False)
    REG->>REG: gate checks requires_approval
    REG->>T: only the no-approval tool runs
    T->>TBL: UPDATE ticket status / summary
    TBL-->>T: ok
    T-->>REG: ToolResult(ok=True)
    REG-->>N: ToolResult(ok=True)
    N-->>N: return {"completed_nodes": [...]}
```

### The design decision: one transaction for the queue

All rows go in a single `session.begin()` transaction. The reasoning:

- A partially-written queue is worse than none — a human approving *half* of a
  refund plan is not a state the product can show
- The rows are small and few (at most one consequential action plus the bookkeeping
  row), so the transaction is cheap
- The insert is idempotent *per run* — a resumed run records its own plan again only
  because the checkpointer resumes at node boundaries, and a re-run creates new rows
  for the new `workflow_run_id`

### Failure handling: caught, recorded, not fatal

```python
def _record_actions(*, ticket_id, workflow_run_id, actions) -> list[str]:
    """Insert the rows; return error strings instead of raising."""
    if not actions or not ticket_id:
        return []
    try:
        with session.begin() as session:
            repo.bulk_add(...)
            session.flush()
    except SQLAlchemyError:
        return ["failed to record resolution actions"]
    return []
```

The DB failure path is deliberately narrow — only `SQLAlchemyError` is caught. A
genuine programming bug (a wrong column, a bad type) must surface, not be swallowed.
The returned strings are appended to the node's `errors` slice, which is exactly the
shape the frontend already renders for other nodes.

---

## Evolution 2: The Registry Call Contract

### What the node had to learn about the tools

The tools are plain functions with the ticket id as the **first positional argument**
(`update_ticket(ticket_id, status=None, summary=None)`), but a `PlannedAction`'s
`args` dict is a *payload* — it does not carry the id. The node bridges the two:

```python
payload = dict(action.args)          # copy — never mutate the state
payload.setdefault("ticket_id", ticket_id)
result = await registry.execute(action.tool, payload, approved=False)
```

```mermaid
flowchart LR
    PA["PlannedAction<br/>{tool: 'update_ticket',<br/>args: {'note': '...'}}"] --> C["copy args<br/>setdefault('ticket_id', id)"]
    C --> REG["ToolRegistry.execute<br/>(tool, args, approved=False)"]
    REG --> F["tool function<br/>update_ticket(ticket_id, ...)"]
```

Two rules make this safe:

1. **`dict(action.args)` — a copy.** The node must never mutate `state["plan"]`;
   the plan is a committed slice that other nodes and the frontend still read.
2. **`setdefault`, not assignment.** If a future action carries its own
   `ticket_id` in the payload, that value wins; the node only fills in what is absent.

### Why `approved=False` is an infrastructure rule, not a parameter

The registry's gate (`ToolPolicy.execute_guard`) refuses any tool in
`APPROVAL_REQUIRED_TOOLS` — `create_refund_request`, `reset_demo_setting`,
`delete_workspace` and the rest — whenever `approved` is false. Because the node
*hard-codes* `approved=False`, the guarantee cannot be bypassed by:

- a bug in `plan_actions`
- a tampered state replayed from the checkpointer
- a future model-written `approval_required` flag

The only way a consequential action ever runs is a human approving it in Phase 11,
where the resume path passes `approved=True` explicitly from the approval decision.

```mermaid
sequenceDiagram
    autonumber
    participant H as Human (Phase 11)
    participant API as POST /approvals/{id}/approve
    participant RS as resume_workflow
    participant REG as ToolRegistry
    participant POL as ToolPolicy gate

    Note over REG: Phase 10-4 stops here —<br/>the node only ever offers with approved=False
    H->>API: approve the request
    API->>RS: Command(resume=...)
    RS->>REG: execute(tool, args, approved=True)
    REG->>POL: gate sees approval granted
    POL-->>REG: allowed
    REG-->>RS: ToolResult(ok=True)
```

---

## Evolution 3: Tracing the Refusal

### The observability seam

Every tool call the node makes is reported to the tracing seam:

```python
trace.record_tool_calls(
    workflow_run_id=..., ticket_id=...,
    calls=[
        {
            "tool": "create_refund_request",
            "status": "refused",
            "requires_approval": True,
            "error": "create_refund_request requires human approval",
        },
        ...
    ],
)
```

A refused action gets `status="refused"` and `requires_approval=True` — not
`"error"`. That distinction is what makes the run inspectable:

- **`workflow_events`** (F13) show the tool call, its timing and the refusal reason
- The `GET /tickets/{id}/events` endpoint returns them unchanged
- An operator can tell "the system wanted to refund and stopped correctly" from
  "the system tried and failed"

### The no-raise contract, inherited

`ToolRegistry.execute` never raises: unknown tools, gate refusals and tool-internal
errors all come back as a `ToolResult` with `ok=False`. `execute_resolution` therefore
needs no `try/except` around the loop at all — the contract *is* the error handling.
A raise from a tool would be a bug in the tool, and it should surface as one.

---

## Current Infrastructure State After Phase 10-4

```mermaid
flowchart TB
    subgraph "Run path"
        API["POST /tickets/{id}/run"] --> WS[workflow_service]
        WS --> G[LangGraph astream]
        G --> N1[resolution_planning]
        G --> N2[risk_check]
        G --> N3[execute_resolution]
    end

    subgraph "Stores"
        CK[(checkpoints.db<br/>node-boundary state)]
        PG[(support.db / Postgres<br/>tickets · resolution_actions<br/>workflow_events)]
        RD[(Redis / fakeredis)]
        VS[(in-memory vector store)]
    end

    subgraph "Policy + tracing"
        REG[ToolRegistry<br/>ToolPolicy gate]
        LSE[tracing seam<br/>record_llm · record_tool_calls]
        LS[LangSmith<br/>optional]
    end

    N1 --> CK
    N2 --> CK
    N3 --> PG
    N1 --> RD
    N1 --> VS
    N1 -.-> LSE
    N3 -.-> LSE
    REG --> PG
    LSE -.-> LS
    N3 --> REG
```

| Component | Status after P10-4 |
|-----------|--------------------|
| `resolution_actions` table | Now written — first writer is `execute_resolution` |
| Tool registry | First node to call a write tool (`update_ticket`) |
| Approval gate | First exercised by a node; refuses as designed |
| Checkpointer | Unchanged — three new node boundaries, same `thread_id` |
| Tracing | Unchanged seam; new `status="refused"` call records |
| New services | **None** — no new containers, queues, or third-party dependencies |

---

## What Did NOT Change

- **No new services** — Phase 10-4 adds no database, broker or external dependency
- **No new tables** — `resolution_actions` already existed from the baseline schema
- **No new API endpoints** — the nodes are reached through the existing run endpoint
- **No change to the checkpointer** — same SQLite file, same `thread_id` scheme
- **No LLM provider changes** — the planning call uses the same factory; risk check
  and execution are deterministic and make no model calls at all

This is deliberate: Phase 10-4 is a *wiring* phase. The infrastructure was already
built to carry these nodes; the work was making the nodes respect the boundaries
that were already there.

---

## Cost and Scaling Notes

- **One LLM call per resolve run** (planning only). The risk score and the execution
  loop are pure Python — no tokens, no latency beyond the DB write
- **One transaction per resolve run** for the action rows; at most two rows in the
  current design (one consequential + one bookkeeping)
- **The gate check is a frozenset lookup** — O(1), no I/O
- **No background jobs** — execution happens inline in the node, so a slow tool
  slows the run and is visible in `workflow_events` rather than hidden in a queue

---

## Next Steps for Infrastructure

1. **P10-5 — graph wiring**: connect these nodes to `agents/graph.py`, the run API
   and the checkpointer's `thread_id` so a full run can be executed end to end
2. **P11-1 — `human_approval`**: the resume path that passes `approved=True` from a
   human decision; the first place the gate is opened
3. **P11-4 — `memory_update`**: write the run's outcome to customer memory, with the
   secret-scrubbing guardrail applied (no secrets in notes, N7)
4. **Deployment**: the same containers carry this phase — no new image, no new port,
   no new environment variable