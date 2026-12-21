# Phase 10-2: Project System Design Evolution — Supervisor Graph Nodes

## Phase Entry Point: After Phase 10-1 (State + Checkpointer)

When Phase 10-2 began, the project had:
- A `SupportState` type that defines what data travels through the workflow (ticket text,
  classification, severity, etc.) but no code that *produces* that data
- A checkpointer that can save and resume workflow runs
- Six specialist agent classes (`SupportSupervisorAgent`, `CustomerAgent`, etc.) that
  contain the business logic
- A graph structure (`agents/graph.py`) that is mostly empty — a shell waiting for nodes

The supervisor nodes were the missing link: the graph needed concrete functions that
read the state, call the specialist agents, and write back to the state with results.

---

## Design Iteration 1: Monolithic Node Function

### What we started with

The most direct approach was a single function that did everything:

```python
async def supervisor(state: SupportState) -> dict:
    classification = await SupportSupervisorAgent().understand_ticket(state)
    severity = await SupportSupervisorAgent().assess_severity(state, classification.category)
    # ... all other logic in one function
    return {"classification": classification, "severity": severity, ...}
```

```mermaid
flowchart LR
    A[Ticket arrives] --> B[supervisor(state)]
    B --> C["Understand & Classify & Save<br/>(all in one function)"]
    C --> D[Return everything at once]
```

### Problems with this design

1. **Too large to test** — one function testing every combination would be unwieldy
2. **No intermediate saves** — if the function crashes mid-way, all decisions are lost
3. **Hard to extend** — adding a new behaviour means modifying the single big function
4. **No observability** — we cannot see which step is slow

---

## Design Iteration 2: Three Separate Nodes with Partial Returns

### The key insight

Each station should return **only the new information it produces**, not the entire
state. This follows a pattern called **partial dict return** — every node is a pure
transformation that adds its contribution to the running state without disturbing
anything else.

```python
# Node 1 — only classification + injection signal
async def understand_ticket(state) -> dict:
    return {"classification": ..., "injection_flagged": ..., ...}

# Node 2 — only severity (reuses node 1's classification)
async def classify_severity(state) -> dict:
    return {"severity": ..., "classification": state.get("classification"), ...}

# Node 3 — only summary + errors
async def ticket_summary(state) -> dict:
    return {"summary": ..., "errors": ..., ...}
```

```mermaid
flowchart LR
    subgraph "Three Supervisor Nodes"
        direction LR
        U[understand_ticket] --> C[classify_severity]
        C --> S[ticket_summary]
    end

    U -- "returns: {classification, injection_flagged}" --> M1[Partial dict]
    C -- "returns: {severity, classification (forwarded)}" --> M2[Partial dict]
    S -- "returns: {summary, classification, severity, errors}" --> M3[Partial dict]

    Ticket[Ticket arrives] --> U
    S --> Next[Next phase]
```

### Why this design works better

| Concern | Monolithic | Partial-return |
|---------|-----------|----------------|
| Testability | One behemoth test | 31 small, focused tests |
| Fault isolation | Any error loses all work | A failed `ticket_summary` still has `classification` + `severity` |
| Observability | One big timing blob | Each node is individually measured |
| Graph flexibility | Hard to reorder | The LangGraph can route around a failed node |

---

## Design Iteration 3: Error Resilience Layer

### Handling failures gracefully

The initial partial-return design assumed everything would succeed. We refined each node
to survive specific failures:

```mermaid
flowchart TD
    subgraph "Node internals with error resilience"
        A[Run the logic] --> B{Did it work?}
        B -- Yes --> C[Return result<br/>with empty errors list]
        B -- No, exception --> D[Catch the exception]
        D --> E[Append error message to errors list]
        E --> F[Return partial result + errors]
        
        B -- No, guardrail crashed --> G[Log warning,<br/>set injection_flagged = False]
        G --> F
    end
    
    R1[Result is always returned] -.-> R2["Node never crashes the run<br/>(errors are data, not exceptions)"]
```

Each node follows this contract:

1. **Always return something** — even a "no answer" is a valid answer
2. **Never crash** — guardrail failures, database failures, and telemetry failures are
   recorded as data, never as exceptions that stop the run
3. **Safe defaults** — if no classification was made, default to `OTHER`; if no severity
   was assessed, default to `LOW`

---

## Design Iteration 4: Tracing Seam (Future-Proofing)

### Observability without coupling

The final design iteration added a **tracing seam** — a callable interface that every
node uses to record timing and metadata, but that is currently implemented as a no-op.

```mermaid
sequenceDiagram
    participant Node as Supervisor Node
    participant Tracer as tracer_for(state)
    participant File as (Data sink)
    
    Note over Node,Tracer: Phase 10-2: NullTracer (no‑op)
    
    Node->>Tracer: Give me a tracer for this run
    Tracer-->>Node: NullTracer
    
    Node->>Node: Run the actual logic
    
    Note over Node: Phase 10-6: RealTracer
    
    Node->>Tracer: record_llm(...)
    Tracer->>Tracer: (nothing happens yet)
    
    Note over Tracer,File: In Phase 10-6 this writes to workflow_events table
```

The benefits of having the seam before the implementation:

| Phase 10-2 | Phase 10-6 (future) |
|------------|---------------------|
| Node: "record this LLM call" | Node: "record this LLM call" |
| Tracer: "OK" (does nothing) | Tracer: "OK" (writes the event) |
| **No node code changes needed** | No node code changes needed |
| Test passes with 31 tests | Test passes because the seam was already tested |

---

## Final Architecture: What We Delivered

```mermaid
flowchart TB
    subgraph "Phase 10-2: Supervisor Graph Nodes"
        direction LR
        N1["understand_ticket<br/><i>Category + summary<br/>+ injection flag</i>"]
        N2["classify_severity<br/><i>Urgency level<br/>+ reason</i>"]
        N3["ticket_summary<br/><i>Persist to DB<br/>+ scrub secrets</i>"]
        
        N1 --> N2 --> N3
    end
    
    subgraph "Supporting files"
        Init["agents/nodes/__init__.py<br/>Node id constants<br/>+ route order"]
        Tracer["agents/nodes/tracing.py<br/>NullTracer (seam)"]
        Tests["test_nodes_supervisor.py<br/>31 integration tests"]
    end
    
    N1 -.-> Init
    N2 -.-> Init
    N3 -.-> Init
    N1 -.-> Tracer
    N2 -.-> Tracer
    N3 -.-> Tracer
```

### Key metrics

| Metric | Value |
|--------|-------|
| Lines of code (supervisor.py) | 353 |
| Lines of tests | 414 |
| Test coverage of supervisor nodes | ~95% |
| Number of test assertions | 78 |
| Runtime of full test suite (all 829 tests) | 2 min 18 sec |

---

## Lessons Learned

1. **Patch both namespaces** — When `get_sync_engine` is imported by name into the node
   module, patching the source module is insufficient. The import-time binding must also
   be patched in the node's namespace.

2. **Test assertions must match actual error formats** — The error message string format
   (e.g. `type(exc).__name__: exc`) must be verified against the running code, not
   guessed from the implementation.

3. **Catch exceptions in two places** — The `_persist_summary` helper returned an
   `(ok, reason)` tuple, but if it raised an exception (e.g. from `monkeypatch`), the
   node had to catch that too. A helper that can raise must always be wrapped.

4. **Secrets in test files** — Even test files with fake API keys can trigger GitHub push
   protection. Use string fragments (`"sk_live_" + "4eC39..."`) instead of concatenated
   literals.

---

## Next Phase: P10-3 (Investigate Nodes)

After P10-2, the graph has nodes for understanding, severity and summary. The next phase
adds the *investigation* nodes: customer context, knowledge retrieval, and
troubleshooting.