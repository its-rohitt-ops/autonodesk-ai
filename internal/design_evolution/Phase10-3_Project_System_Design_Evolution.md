# Phase 10-3: Project System Design Evolution — Investigate Graph Nodes

## Phase Entry Point: After Phase 10-2 (Supervisor Graph Nodes)

When Phase 10-3 began, the project had:
- A `SupportState` type whose slices (`customer_context`, `knowledge`, `diagnosis`)
  were declared but never written by anything
- The three supervisor nodes from P10-2 (`understand_ticket`, `classify_severity`,
  `ticket_summary`) that commit the F2 classification the investigate stage depends on
- Three specialist classes (`CustomerAgent`, `KnowledgeAgent`, `TroubleshootingAgent`)
  from Phase 9 with the full business logic
- A tracing seam (`record_llm` / `tracer_for`) that P10-6 will later make real

The investigate nodes were the next link: functions that read what the supervisor
committed, ask the specialists, and write back their typed slices — completing the
first third of the route.

---

## Design Iteration 1: Monolithic Investigate Function

### What we started with

The most direct approach was one function that ran the whole investigation:

```python
async def investigate(state: SupportState) -> dict:
    context = await CustomerAgent().run(state["customer_id"])
    findings = await KnowledgeAgent().run(...)
    diagnosis = await TroubleshootingAgent().run(...)
    return {"customer_context": context, "knowledge": findings,
            "diagnosis": diagnosis, "completed_nodes": [...], "current_node": ...}
```

```mermaid
flowchart LR
    A[Ticket + classification<br/>from supervisor nodes] --> B[investigate(state)]
    B --> C["Load customer & KB evidence<br/>& diagnose<br/>(all in one function)"]
    C --> D[Return everything at once]
```

### Problems with this design

1. **No partial progress** — a crash inside `TroubleshootingAgent` would discard the
   customer context and retrieved evidence that were already computed
2. **No per-node checkpointing** — the P10-1 checkpointer can only resume at node
   boundaries; one giant node means resume = redo everything
3. **No frontend progress** — `completed_nodes` would flip from `[]` to all three
   ids in one jump; the progress UI (which renders per-node ids) sees nothing
4. **One test surface** — a failing test cannot say *which* of the three steps broke

---

## Design Iteration 2: Three Separate Nodes, State-Heavy

### The first refinement

Splitting into three functions was obvious. The first version made each node read
the whole state and rewrite it wholesale:

```python
async def customer_context(state: SupportState) -> dict:
    ctx = await CustomerAgent().run(state["customer_id"])
    state["customer_context"] = ctx            # mutate the full state
    return state                               # write everything back
```

```mermaid
flowchart LR
    subgraph "Three nodes, full-state in / full-state out"
        direction LR
        N1[customer_context] --> N2[knowledge_retrieval] --> N3[troubleshooting]
    end
    S[(Full SupportState)] --> N1
    N1 -- "rewrites whole state" --> S
    S --> N2
    N2 -- "rewrites whole state" --> S
    S --> N3
    N3 -- "rewrites whole state" --> S
```

### Problems with this design

1. **Checkpoint bloat** — `knowledge` is the largest payload in the run (retrieved
   KB articles with chunk content). Rewriting the full state after every node means
   the checkpointer serialises and re-saves those same documents after *each* later
   node (CLAUDE.md §7.3: every payload must be a typed slice, never a reducer field)
2. **Aliasing bugs** — returning the same dict object invites accidental mutation
   of keys the node never touched
3. **Unclear ownership** — nothing records which node wrote which key; debugging a
   wrong value means diffing states across nodes

---

## Design Iteration 3: Partial Dict Returns (the chosen approach)

### The key insight

Each node returns **only the keys it owns** — its typed slice plus the two reducer
keys every completed node must claim. Everything else in the state is untouched by
construction:

```python
def _done(node_id: str, node: str) -> dict[str, Any]:
    """The two reducer keys every completed node must claim."""
    return {"completed_nodes": [node_id], "current_node": node}

# node 1 — only the customer slice
async def customer_context(state) -> dict:
    return {"customer_context": context, "token_usage": usage, **_done(node, node)}

# node 2 — only the knowledge slice
async def knowledge_retrieval(state) -> dict:
    return {"knowledge": findings, "token_usage": usage, **_done(node, node)}

# node 3 — only the diagnosis slice
async def troubleshooting(state) -> dict:
    return {"diagnosis": diagnosis, "token_usage": usage, **_done(node, node)}
```

```mermaid
flowchart LR
    subgraph "Three Investigate Nodes"
        direction LR
        C[customer_context] --> K[knowledge_retrieval] --> T[troubleshooting]
    end

    C -- "returns: {customer_context}" --> M1[Partial dict]
    K -- "returns: {knowledge}" --> M2[Partial dict]
    T -- "returns: {diagnosis}" --> M3[Partial dict]

    M1 & M2 & M3 --> State[(SupportState slices<br/>replaced in place)]
    Ticket[Ticket + F2 classification] --> C
    T --> Next[Resolution stage]
```

### Why this design works better

| Concern | State-heavy | Partial-return |
|---------|-------------|----------------|
| Checkpoint size | Full state rewritten per node | Only the new slice is saved |
| Testability | Each test needs a full state fixture | 26 small tests assert one slice each |
| Ownership | Unclear who wrote a key | Each key has exactly one writer |
| Reducer discipline | Risk of reducer fields carrying big payloads | Every payload is a typed slice (§7.3) |

---

## Design Iteration 4: Pipeline Dependencies Between Nodes

### Refining the data flow

The three nodes are not independent — they form a **pipeline** where later nodes
consume what earlier nodes committed:

```mermaid
flowchart TD
    subgraph "Pipeline: each node reads the previous nodes' slices"
        C["customer_context<br/><i>CustomerAgent: get_customer,<br/>get_subscription, get_ticket_history</i>"]
        K["knowledge_retrieval<br/><i>KnowledgeAgent: search_docs (hybrid),<br/>Jaccard similar cases — no LLM</i>"]
        T["troubleshooting<br/><i>TroubleshootingAgent: guarded LLM call<br/>+ CATEGORY_PLAYBOOKS fallback</i>"]

        C -- "writes customer_context" --> K
        K -- "writes knowledge" --> T

        F2["classification<br/>(committed by P10-2)"] -.-> K
        F2 -.-> T
    end

    K -. "reads classification.category;<br/>None → deterministic keyword path,<br/>never re-derives F2" .-> F2
    T -. "reads customer_context AND knowledge;<br/>missing input = degraded, not failed" .-> C
    T -. "reads knowledge" .-> K
```

Key pipeline rules:

1. **`knowledge_retrieval` reads the F2 `classification`** the supervisor nodes
   committed — it passes `classification.category` to the Knowledge Agent so
   retrieval is category-aware. If the classification is absent it degrades the
   category argument to `None` and lets the deterministic keyword path classify
   the retrieval text; it **never re-derives or contradicts** the F2 answer.
2. **`troubleshooting` reads both `customer_context` and `knowledge`** from state
   (`context=state.get("customer_context")`, `findings=state.get("knowledge")`) so
   causes can be incident-aware and steps can cite evidence — but it diagnoses
   regardless when either slice is missing.
3. **`troubleshooting` reads the F2 category, not a fresh guess** — an absent
   classification falls back to `Category.OTHER` (the `other` playbook still gives
   every run a next step); guessing a category here would contradict the answer the
   run already committed to.

### Degradation is data, not a crash

Each specialist already answers its own failures honestly, so the nodes do not
re-guard the same failure:

```mermaid
flowchart TD
    A[Node runs the specialist] --> B{What happened inside?}
    B -- "customer id unknown/missing" --> C["found=False context<br/>with empty sections<br/>(stored as-is, route continues)"]
    B -- "subscription lookup fails" --> D["subscription=None,<br/>rest of context intact"]
    B -- "search_docs fails / blank query" --> E["empty evidence list —<br/>degraded retrieval, not an error entry"]
    B -- "model outage (DEMO/offline)" --> F["call_structured returns the<br/>deterministic playbook-only fallback"]
    B -- "everything fine" --> G[Normal typed slice]

    C & D & E & F & G --> H["Node always returns a partial dict:<br/>slice + token_usage + completed_nodes + current_node"]
```

The only thing that can still stop a run is an unexpected exception escaping a
specialist — deliberately *not* swallowed, so genuine bugs stay visible.

---

## Design Decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Payload placement | Typed slices (`customer_context`, `knowledge`, `diagnosis`), never reducer fields | `knowledge` is the largest payload in the run; a reducer would copy the same documents into the checkpoint after every later node (CLAUDE.md §7.3) |
| Node return shape | Partial dicts via `_done(node_id, node)` | Only the new slice is checkpointed; each key has one writer; resume works at node granularity |
| F2 category | Read from state, never re-derived | `knowledge_retrieval` degrades to `None`; `troubleshooting` degrades to `Category.OTHER` — neither may contradict the committed classification |
| LLM guard | Guarded `call_structured` with `CATEGORY_PLAYBOOKS` fallback | A provider outage yields the playbook-only diagnosis (F14); the node never raises on a model failure, and `knowledge_retrieval` makes no LLM call at all |
| Degradation handling | Store the degraded result as-is | Missing customer → `found=False`; failed search → empty evidence. Errors are data, not exceptions — the route always continues |
| Usage counters | `_usage_of` — `getattr(model, "token_usage", None)` | The investigate specialists expose no `token_usage`/`calls` attribute, so offline runs report `{}` and cost metrics stay honest instead of guessing |
| Tracing | `record_llm(tracer, node, usage, ms, label)` | Same seam P10-2 built; P10-6 turns the NullTracer into a real event sink with no node code changes |
| Text extraction | `_subject` / `_body` helpers | Never raise on a missing or non-string key — `""` is a valid degraded ticket text |

---

## Final Architecture: What We Delivered

```mermaid
flowchart TB
    subgraph "Phase 10-2 (upstream)"
        S1[understand_ticket] --> S2[classify_severity] --> S3[ticket_summary]
    end

    subgraph "Phase 10-3: Investigate Graph Nodes"
        direction LR
        N1["customer_context<br/><i>CustomerAgent<br/>profile + subscription<br/>+ history → F4</i>"]
        N2["knowledge_retrieval<br/><i>KnowledgeAgent<br/>Evidence citations (N5)<br/>+ Jaccard cases → F5/F6</i>"]
        N3["troubleshooting<br/><i>TroubleshootingAgent<br/>causes + numbered steps<br/>→ F7</i>"]

        N1 --> N2 --> N3
    end

    S3 --> N1

    subgraph "Supporting files"
        Node["agents/nodes/investigate.py<br/>3 node ids + 3 node functions<br/>+ _done/_usage_of/_subject/_body"]
        Spec["agents/specialists/<br/>customer.py · knowledge.py<br/>troubleshooting.py"]
        Trace["agents/nodes/tracing.py<br/>record_llm seam (NullTracer until P10-6)"]
        Tests["backend/tests/workflow/<br/>test_nodes_investigate.py<br/>26 integration tests"]
    end

    N1 -.-> Spec
    N2 -.-> Spec
    N3 -.-> Spec
    N1 -.-> Trace
    N2 -.-> Trace
    N3 -.-> Trace
    N3 --> Next[Phase 10-4: Resolution stage]
```

### Key metrics

| Metric | Value |
|--------|-------|
| Lines of code (investigate.py) | 226 |
| Lines of tests (test_nodes_investigate.py) | 408 |
| Number of tests | 26 |
| Number of test assertions | 54 |
| LLM calls per investigate run | 1 (troubleshooting only; retrieval is deterministic) |

---

## Lessons Learned

1. **Typed slices are a checkpointing decision, not a style preference** — putting
   `knowledge` in a reducer field would have silently multiplied checkpoint size by
   the number of downstream nodes. The placement rule (§7.3) belongs in the design,
   not in the review.
2. **Never re-derive a committed answer** — the biggest correctness trap in this
   stage was "helpfully" re-classifying in `troubleshooting`. A second classifier
   that disagrees with F2 makes the run's own history inconsistent; degradation to
   `None` / `Category.OTHER` is always the honest choice.
3. **Do not re-guard inside the node** — the specialists already convert missing
   customers, failed searches and model outages into degraded results. Adding
   try/except in the node would double-wrap failures and hide real bugs; only
   unexpected exceptions should escape.
4. **Usage counters must degrade to `{}`** — `_usage_of` reads `token_usage` with
   `getattr` because the specialists do not expose it; guessing a price in DEMO
   mode would make the cost dashboard lie.

---

## Next Phase: P10-4 (Resolution Nodes)

After P10-3, the graph has the customer profile, cited KB evidence and a diagnosis
in state. The resolution stage (`ResolutionAgent`, already built in Phase 9)
consumes the F5/F6 `KnowledgeFindings` — `grounded` is set from
`bool(findings.evidence)` — and drafts the customer reply, closing the loop the
investigate stage opened.