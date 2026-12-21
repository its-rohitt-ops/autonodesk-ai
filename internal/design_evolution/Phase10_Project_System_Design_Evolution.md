# Phase 10 — Project System Design Evolution

*How the CloudDesk system design evolves through P10-1 → P10-6, from "six specialists nobody orchestrates" to one durable LangGraph journey that pauses for a human, records every step, and cannot lose a paused ticket.*

> Phase 10 is the orchestration phase. Its starting point is a platform with six excellent,
> stateless specialists (Phase 9), a guarded tool registry (Phase 7), deterministic rules (Phase 7)
> and two-tier memory (Phase 8) — but no route between them, no shared record, and no way to stop
> mid-ticket. Its ending point is a single graph (`agents/graph.py`) whose shape is exactly
> CLAUDE.md §7.3, whose state has merge rules instead of overwrite-everything, whose store survives
> a restart, and whose every node, tool call and LLM call is inspectable.

---

## Starting point — what exists before Phase 10

After Phases 1–9 the platform has a secured API, persistence, a knowledge pipeline, guarded tools,
deterministic policy, four safety guards, memory, and six specialists. What it does **not** have is
anything that puts them in an order:

```mermaid
graph LR
    subgraph Before["The state before Phase 10"]
        T[Ticket] --> SVC["ticket_service"]
        SVC -->|calls one function at a time| F1[SupportSupervisorAgent]
        SVC -->|calls one function at a time| F2[CustomerAgent]
        SVC -->|calls one function at a time| F3[KnowledgeAgent]
        SVC -.->|"no route between them"| X[No order<br/>No shared record<br/>No pause<br/>No trace<br/>No resume]
    end
    P1["Phase 11 needs an interrupt<br/>— impossible without a store"]
    P2["UI needs live progress<br/>— impossible without persisted state"]
    style Before fill:#ffebee
    style P1 fill:#fff8e1
    style P2 fill:#fff8e1
```

The problems this phase must solve (CLAUDE.md §7.3, §4.1; PLAN_PHASE Phase 9):

1. **F2/F3/F7/F8/F11** — the ten nodes of §7.3 must run in order and each own one contract.
2. **F13** — every node, tool call and LLM call must be inspectable with timing.
3. **§4.1 step 5–7** — `human_approval` calls `interrupt()`, the graph pauses, and Phase 11 resumes
   with `Command(resume=…)` **from a stored checkpoint**, not from process memory.
4. **§7.3** — reducers: `errors` and `completed_nodes` append; `token_usage` sums via `merge_usage`.
5. **F14** — the graph must run offline with no API key, and telemetry failures must not fail the run.

Design decisions taken up front:

1. **State and store are their own modules** (`agents/state.py`, `agents/checkpointer.py`) — the
   graph, the run service and the resume path all read the same two contracts, so no of them can
   invent their own idea of "what a run knows".
2. **`thread_id` is a pure function of `workflow_id`** — one identity, so a resume and its original
   run file under the same key by construction, not by convention.
3. **One route, written in the spec** — the node ids are fixed by §7.3 and the UI renders them
   directly as progress; no dynamic routing that would make the progress bar unpredictable.
4. **Tracer is a side channel** — it observes; it never decides, and its failures are swallowed so
   observability can never take down a customer's ticket.

---

## P10-1 · Support state and checkpointer

This is the foundation sub-task, and the one this document starts from in detail. Everything else
in Phase 10 plugs into what it produces.

### Step 1 — the naive version: one dict, overwrite everything

The obvious first design is a plain dict that each node overwrites:

```mermaid
graph TD
    subgraph Naive["Design A — one plain dict"]
        S1["state = {ticket_id, ...}"]
        N1["node returns {'diagnosis': ...}"] --> S1
        N2["node returns {'diagnosis': ...}"] --> S1
        N3["node returns {'completed_nodes': ['a']}"] --> S1
        N4["node returns {'completed_nodes': ['b']}"] --> S1
    end
    S1 --> BAD1["completed_nodes = ['b']<br/>'a' is gone — progress bar lies"]
    S1 --> BAD2["token_usage = last node only<br/>cost is under-reported"]
    S1 --> BAD3["errors = last node only<br/>the failure story is lost"]
    style Naive fill:#ffebee
    style BAD1 fill:#ffcdd2
    style BAD2 fill:#ffcdd2
    style BAD3 fill:#ffcdd2
```

Three concrete failures, all of them silent:

- `completed_nodes` is the list the UI renders as progress. Overwrite it and the operator sees a
  ticket that "skipped" five steps.
- `token_usage` is the number finance looks at. Overwrite it and a ticket that cost four model
  calls is reported as having cost one.
- `errors` is read by a human debugging a run. Overwrite it and the first three failures vanish.

The deeper problem: LangGraph hands each node a **partial** dict, so "overwrite" is the default
merge — the failure is what you get if you do nothing.

### Step 2 — typed slices plus three merge rules

The fix is to separate the state into three kinds of content and give each one the merge behaviour
it needs. This is what `agents/state.py` does:

```mermaid
graph TD
    subgraph State["SupportState — agents/state.py"]
        direction TB
        ID["Identity<br/>ticket_id · ticket_reference<br/>(set once at start)"]
        SLICES["Typed slices — last write wins<br/>classification · severity · customer_context<br/>knowledge · diagnosis · plan · escalation · risk · summary"]
        RED["Reducer fields — merge, never overwrite<br/>errors (merge_errors)<br/>completed_nodes (merge_nodes)<br/>token_usage (merge_usage)"]
        CUR["current_node — where we are now"]
    end

    SLICES --> W["A node that sets `diagnosis`<br/>replaces the previous one<br/>'the current diagnosis' is the point"]
    RED --> R1["merge_errors: append, keep order,<br/>drop exact repeats only"]
    RED --> R2["merge_nodes: append, keep order,<br/>drop repeats (a resumed node)"]
    RED --> R3["merge_usage: sum counters + cost,<br/>recompute a stale total"]

    style State fill:#e8f5e9
    style RED fill:#c8e6c9
    style SLICES fill:#e3f2fd
    style ID fill:#eceff1
```

The `Annotated[...]` metadata on the three reducer keys **is** the merge rule — that is the whole
reason `SupportState` exists as its own class instead of reusing the reducer-free `AgentState` that
Phase 9 declared in `backend/app/schemas/workflow.py`. The two share the same keys by design;
`as_agent_state()` is the single place that says so.

### Step 3 — what each reducer refuses to do

Each rule was chosen by imagining the worst thing it could do:

```mermaid
graph LR
    subgraph Decisions["The merge rules and the failure each one prevents"]
        ME["merge_errors"] --> ME1["Does NOT dedupe by subject<br/>→ two nodes failing on the same<br/>ticket for different reasons<br/>are two real facts"]
        MN["merge_nodes"] --> MN1["Does NOT sort<br/>→ this list is the UI's<br/>progress bar; sorting<br/>would lie about order"]
        MU["merge_usage"] --> MU1["Does NOT trust a reported total<br/>→ recomputes from parts when<br/>parts exceed the total"]
        MU2["Does NOT keep float dust<br/>→ counts become int,<br/>cost rounds to 6 dp"]
    end
    style Decisions fill:#e8f5e9
```

And one shared rule for untrusted numbers — `normalise_usage()` — because a vendor's usage report
is external input in the same sense the ticket text is:

- missing counters become `0`, never `None` (one vendor reporting two of four numbers cannot poison
  a total);
- non-numeric values are dropped, not raised on (a `"free"` cost is a bad provider response, not a
  reason to lose a workflow state);
- booleans are dropped (`True` as a token count is a bug, not a token).

### Step 4 — the naive store: keep the state in memory

The next obvious design holds the state in a Python dict inside the process:

```mermaid
graph TD
    subgraph NaiveStore["Design A — state in process memory"]
        RUN1["Run w-1"] --> MEM["dict of workflow_id → state"]
        RUN2["Run w-2"] --> MEM
    end
    MEM --> D1["Restart the server → every<br/>paused ticket is gone"]
    MEM --> D2["Second worker process<br/>cannot see run w-1"]
    MEM --> D3["Phase 11's interrupt() cannot<br/>pause for hours"]
    style NaiveStore fill:#ffebee
    style D1 fill:#ffcdd2
    style D2 fill:#ffcdd2
    style D3 fill:#ffcdd2
```

This kills three requirements at once. CLAUDE.md §4.1 step 5 says `human_approval` calls
`interrupt()` and the checkpointer stores the state under a `thread_id` — an approval that waits two
days cannot live in a process dict.

### Step 5 — the durable store, chosen by one setting

`agents/checkpointer.py` makes the store a **choice from configuration**, which is what lets tests
run off-disk and the app run durable from the same code:

```mermaid
graph TD
    CFG["Settings.CHECKPOINT_DB_PATH"] --> Q{":memory:?"}
    Q -->|yes| MEM["InMemorySaver<br/>tests · offline demos"]
    Q -->|"file path"| DRV{"langgraph-checkpoint-sqlite<br/>installed?"}
    DRV -->|yes| ASYNC["AsyncSqliteSaver<br/>./data/checkpoints.db<br/>survives restart"]
    DRV -->|no| FALL["log ONE warning<br/>→ InMemorySaver<br/>never crash the app"]

    MEM --> USE1["GET /tickets/{id}/workflow<br/>every 2 s"]
    ASYNC --> USE2["interrupt() pauses for hours<br/>Command(resume=…) later"]
    ASYNC --> USE3["restart picks a paused<br/>ticket back up"]

    style CFG fill:#eceff1
    style ASYNC fill:#c8e6c9
    style MEM fill:#e3f2fd
    style FALL fill:#fff8e1
```

Two deliberate properties:

- **The durable store is opened as a context manager** (`open_checkpointer()`), because an
  `aiosqlite` connection must be entered to be usable and must be closed on exit. The synchronous
  factory (`get_checkpointer()`) answers only `:memory:` and says so in a warning — it refuses to
  bind an event loop on someone's behalf.
- **`thread_id` is a pure function of `workflow_id`** (`thread_id_for()`), matching the unique
  `String(64)` column on `workflow_runs`. A resume and its original run therefore derive the same
  key with no shared convention to drift out of sync.

### Step 6 — the shape P10-1 hands to the rest of the phase

```mermaid
graph LR
    subgraph P101["P10-1 output"]
        ST["SupportState<br/>+ merge_usage<br/>+ merge_errors<br/>+ merge_nodes"]
        CP["checkpointer<br/>thread_id_for()<br/>open_checkpointer()"]
    end

    ST --> N1["P10-2/3/4 nodes<br/>return partial dicts"]
    CP --> N5["P10-5 graph wiring<br/>compile(checkpointer=…)"]
    CP --> N7["Phase 11 interrupt<br/>and Command(resume=…)"]
    ST --> N6["P10-6 tracer<br/>reads state, never writes it"]

    style P101 fill:#c8e6c9
```

Every later sub-task consumes exactly these two contracts. That is the reason they were built
first: a journey you cannot pause safely is a journey you cannot trust with a customer's money.

---

## P10-2 · Supervisor graph nodes

Two nodes (`understand_ticket`, `classify_severity`) become real stops on the route, wrapping the
Phase 9 supervisor with the §7.3 node shape.

```mermaid
graph TD
    subgraph P102["Design after P10-2"]
        IN["SupportState in"] --> A["understand_ticket<br/>Classification + one-line summary"]
        A --> B["classify_severity<br/>SeverityAssessment (rule floor)"]
        B --> OUT["SupportState out"]
        A -.->|records| TR["node_started / node_completed<br/>+ llm record"]
        B -.->|records| TR
    end
    RF["rules.rule_severity<br/>can only RAISE"] --> B
    style P102 fill:#e3f2fd
    style RF fill:#fff8e1
```

Key change from Phase 9: the specialist is no longer called directly by a service. It is called by
a **node**, which owns the state merge and the trace, and the node returns only a partial dict —
`{"classification": …, "token_usage": …, "completed_nodes": ["understand_ticket"]}`.

---

## P10-3 · Investigate graph nodes

Three nodes (`customer_context`, `knowledge_retrieval`, `troubleshooting`) join the route. This is
where the "never put large documents into reducer fields" rule earns its keep.

```mermaid
graph TD
    subgraph P103["Design after P10-3"]
        A["customer_context"] --> B["knowledge_retrieval"] --> C["troubleshooting"]
    end
    A -->|"CustomerContext (typed slice,<br/>replaced, not stacked)"| S[(SupportState)]
    B -->|"KnowledgeFindings — evidence +<br/>similar cases in a SLICE,<br/>never in a reducer field"| S
    C -->|"Diagnosis (typed slice)"| S
    B -->|"+ completed_nodes append"| S
    style P103 fill:#e3f2fd
    style S fill:#c8e6c9
```

`knowledge_retrieval` is the node that would break a naive design: it produces the largest payload
in the workflow. Putting retrieved articles in a list reducer would re-write them to the store after
every subsequent node. They live in the `knowledge` slice, which is replaced once.

---

## P10-4 · Resolution and risk nodes

`resolution_planning` and `risk_check` join, and the route gains its first **decision point**.

```mermaid
graph TD
    P["resolution_planning<br/>ResolutionPlan + drafted reply"] --> R["risk_check<br/>assess_risk()"]
    R -->|"approval-required action<br/>policy escalation<br/>severity critical<br/>injection detected<br/>output validation failed"| HIGH["risk = high"]
    R -->|otherwise| LOW["risk = low"]
    HIGH --> E1["→ escalation (P11-3)"]
    HIGH --> E2["→ human_approval (P11-1)"]
    LOW --> E3["→ execute_resolution"]
    style P fill:#e3f2fd
    style HIGH fill:#ffcdd2
    style LOW fill:#c8e6c9
```

`assess_risk()` is deterministic — it reads the plan and the state, it does not ask the model. The
model proposed the wording; the rules decide the route. That is §7.2 unchanged, one node later.

---

## P10-5 · Graph wiring and run API

The stops are connected into the §7.3 route and exposed as `POST /tickets/{id}/run` → `202`.

```mermaid
graph TD
    START(("start")) --> N1["understand_ticket"] --> N2["classify_severity"] --> N3["customer_context"]
    N3 --> N4["knowledge_retrieval"] --> N5["troubleshooting"] --> N6["resolution_planning"] --> N7["risk_check"]
    N7 -->|escalation_required| N8["escalation"]
    N7 -->|approval pending| N9["human_approval (interrupt)"]
    N7 -->|low risk| N10["execute_resolution"]
    N9 -->|approved| N10
    N9 -->|rejected| N8
    N10 --> N11["ticket_summary"] --> N12["memory_update"] --> ENDN(("END"))
    N8 --> ENDN

    subgraph Wiring["agents/graph.py"]
        N1
        N2
        N3
        N4
        N5
        N6
        N7
        N8
        N9
        N10
        N11
        N12
    end
    CP[("checkpointer<br/>compiled into the graph")] -.->|state after EVERY node| N7
    style Wiring fill:#e8f5e9
    style CP fill:#c8e6c9
    style N9 fill:#fff8e1
```

The wiring decision that matters: the checkpointer is compiled **into** the graph, not wrapped
around it. State is therefore saved after every node by the framework itself, and no node author
has to remember to do it — the one thing you cannot rely on humans to remember is durability.

---

## P10-6 · Workflow tracer and events API

The last sub-task adds the diary. `GET /tickets/{id}/events` returns every node, tool and LLM
record with its duration.

```mermaid
graph LR
    subgraph P106["Design after P10-6"]
        G["Graph run"] --> TR["tracer_for(state)"]
        TR --> EV1["node_started / node_completed<br/>+ duration_ms"]
        TR --> EV2["tool_call records<br/>(through the registry)"]
        TR --> EV3["llm records<br/>tokens · cost · model"]
        EV1 --> DB[("workflow_events")]
        EV2 --> DB
        EV3 --> DB
        DB --> API["GET /tickets/{id}/events"]
    end
    FAIL["telemetry failure"] -.->|"swallowed — never fails the run"| G
    RAW["raw prompt text"] -.->|"never written"| DB
    style P106 fill:#e3f2fd
    style FAIL fill:#fff8e1
    style RAW fill:#ffcdd2
```

Two invariants the phase exits on (PLAN_PHASE Phase 9): **telemetry failures do not fail the run**,
and **raw prompts are not present in `workflow_events`**. The tracer observes; it never decides.

---

## End state — the design at the end of Phase 10

```mermaid
graph TB
    subgraph API["FastAPI :8000"]
        R1["POST /tickets/{id}/run → 202"]
        R2["GET /tickets/{id}/workflow (poll 2 s)"]
        R3["GET /tickets/{id}/events"]
    end

    subgraph GR["agents/"]
        G["graph.py<br/>the §7.3 route"]
        ST["state.py<br/>SupportState + 3 reducers"]
        CP["checkpointer.py<br/>InMemorySaver | AsyncSqliteSaver"]
        ND["nodes/<br/>12 nodes, partial dicts"]
        TR["tracer"]
    end

    subgraph AG["Phase 9 specialists"]
        S1[Supervisor]
        S2[Customer]
        S3[Knowledge]
        S4[Troubleshooting]
        S5[Resolution]
        S6[Escalation]
    end

    subgraph Store["Data stores"]
        DB[(support.db<br/>workflow_runs · workflow_events)]
        CK[(checkpoints.db<br/>state per thread_id)]
        LLM[LLM provider<br/>fake by default]
    end

    R1 --> G
    R2 --> CP
    R3 --> DB
    G --> ST
    G --> CP
    G --> ND
    ND --> TR
    ND --> S1 & S2 & S3 & S4 & S5 & S6
    ND --> LLM
    G --> DB
    CP --> CK
    TR --> DB

    style GR fill:#e8f5e9
    style Store fill:#e3f2fd
    style AG fill:#fff8e1
```

What changed from the starting point, in one line each:

| Before Phase 10 | After Phase 10 |
|---|---|
| Six specialists called one at a time by a service | One fixed route, wired and compiled once |
| No shared record | `SupportState` with three merge rules |
| Progress unknown until the run ended | `completed_nodes` readable every 2 s |
| No way to pause | `interrupt()` at `human_approval`, resumed from a file |
| Restart lost every in-flight ticket | `AsyncSqliteSaver` on `./data/checkpoints.db` |
| Cost under-reported | `merge_usage` sums every node |
| No per-step visibility | `workflow_events` with duration, tokens, cost |