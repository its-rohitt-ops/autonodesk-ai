# Phase 9 — Infrastructure Design Evolution

*How the Phase 9 specialist agents are wired, routed and deployed — component by component, with mermaid diagrams, from "six import graphs" to their place inside the existing container topology.*

> Phase 9's infrastructure story, like Phase 7's: **no new process, no new port, no new
> dependency**. The six specialists are library code inside the existing backend process. The
> interesting infrastructure questions here are *dependency direction* (which infrastructure each
> agent is allowed to touch), *call paths* (the single LLM door and the single tool door), and
> what happens when one of those doors is closed — because every agent was designed to keep
> answering when its infrastructure fails.

---

## Starting point — infrastructure after Phase 8

```mermaid
graph TB
    subgraph Host["Developer machine / single container"]
        BE["FastAPI :8000<br/>backend/app · agents/ · tools/ · memory/ · rag/"]
        DB[(SQLite ./data/support.db<br/>or Postgres)]
        RD[(fakeredis in-process<br/>or Redis :6379)]
        VS[(vector store<br/>in-memory · cache keys in Redis)]
    end
    FE[Next.js :3000] -->|HTTP| BE
    BE --> DB
    BE --> RD
    BE --> VS
    subgraph NotYet["Not built"]
        AG["Specialist agent layer"]
        LLM2["LLM provider door"]
    end
    style AG stroke-dasharray: 5 5
    style LLM2 stroke-dasharray: 5 5
```

Ports in play are unchanged: **:3000** frontend, **:8000** backend, **:6379** Redis, **:6333**
Qdrant (cloud only). Phase 9 adds **zero new ports, zero new containers and zero new
environment variables** — the one new config value, `LLM_PROVIDER`, already exists in
`backend/app/core/config.py` with default `"fake"`.

---

## The dependency map — what each agent imports

The layering rule (CLAUDE.md §4.2) is one-directional: `agents/` may import from
`backend/app/` and `memory/`, never the reverse. Phase 9 makes that map concrete per agent:

```mermaid
graph TD
    subgraph SPECIALISTS["agents/specialists/"]
        SUP["SupportSupervisorAgent (P9-2)"]
        CUS["CustomerAgent (P9-3)"]
        KN["KnowledgeAgent (P9-4)"]
        TRB["TroubleshootingAgent (P9-5)"]
        RES["ResolutionAgent (P9-6)"]
        ESC["EscalationAgent (P9-7)"]
    end
    subgraph BASE["Shared infrastructure (Phases 1–8)"]
        LLM["core/llm.py (P9-1)<br/>call_structured · FakeLLM"]
        RULES["agents/rules.py (P7-1)<br/>rule_category · rule_severity<br/>escalation_decision"]
        GR["core/guardrails.py (P7)<br/>scan_for_injection<br/>validate_customer_output"]
        REG["tools/registry.py (P6)<br/>ToolRegistry.execute"]
        POL["tools/policy.py (P6)<br/>ToolPolicy.describe"]
        MEM["memory/long_term.py (P8-2)<br/>LongTermMemory.recall"]
        SCH["schemas/workflow.py (P9-1)<br/>12 typed contracts"]
    end
    SUP --> RULES
    SUP --> LLM
    SUP --> GR
    CUS --> REG
    CUS --> MEM
    KN --> REG
    TRB --> LLM
    RES --> POL
    RES --> LLM
    RES --> GR
    ESC --> RULES
    ESC --> LLM
    ESC --> GR
    SUP & CUS & KN & TRB & RES & ESC --> SCH
    style LLM fill:#f3e5f5
    style SCH fill:#f3e5f5
```

| Agent | Infra dependencies | LLM call? | Tool calls? |
|---|---|---|---|
| Supervisor | `agents/rules.py`, `core/llm.py`, `core/guardrails.py` (`scan_for_injection`) | yes, via `call_structured` | none |
| Customer | `tools/registry.py` (`get_customer`, `get_subscription`, history, `check_service_status`), `memory/long_term.py` | **none** | yes |
| Knowledge | `tools/registry.py` (`search_docs`), `core/config.py` | **none** | yes |
| Troubleshooting | `core/llm.py` only — pure computation beyond that | yes | none |
| Resolution | `tools/policy.py` (`ToolPolicy.describe`), `core/llm.py`, `core/guardrails.py` (`validate_customer_output`) | yes (draft wording only) | policy reads only |
| Escalation | `agents/rules.py`, `core/llm.py`, `core/guardrails.py` | yes (grey-area only) | none |

Two agents (Customer, Knowledge) make **no model call at all** — their answers are database and
retrieval facts. Two others (Troubleshooting, Resolution, Escalation) touch the model but keep it
to wording or opinion; Supervisor uses the model for classification only.

---

## P9-1 — The single LLM door: `call_structured`

Every model call in the platform passes through one function
(`backend/app/core/llm.py`). No specialist imports a provider SDK, and the provider is chosen
once, at `get_llm()`:

```mermaid
graph LR
    subgraph AGS["Any specialist"]
        A["call_structured(schema, task, text, context, provider, fallback)"]
    end
    A --> GL["get_llm() reads Settings.LLM_PROVIDER"]
    GL -->|"fake (default)"| F["FakeLLM — offline, deterministic<br/>token_usage = 0"]
    GL -->|"any other value"| E["LLMError — refused loudly,<br/>never silently faked"]
    F -->|"schema mismatch or provider error"| FB["fallback (rule-based answer)<br/>the graph never sees an exception"]
    style FB fill:#fff3e0
```

| Concern | P9-1 answer |
|---|---|
| Selection | `get_llm()` branches on `LLM_PROVIDER` (default `"fake"`); an unimplemented provider **raises** rather than quietly falling back to fake — a deployment that thinks it has a model must not be answering from a keyword table |
| Validation | The answer is parsed into the requested Pydantic schema with `extra="forbid"`; an invented field is a failure, not data |
| Fallback | The caller always supplies a deterministic fallback (usually from `agents/rules.py`); provider failure or bad validation returns it, so the infrastructure never blocks a workflow (F14) |
| Cost | The fake provider costs `0.0` USD and makes zero network calls — the whole agent layer runs in CI with no API key |
| Fake behaviour | Severity always LOW (the rule floor raises it); escalation always `False` — policy rules own those decisions, the model never over-rides them |

The FakeLLM answers only three schemas — `Classification`, `SeverityAssessment`,
`EscalationDecisionModel` — and raises `LLMError` for anything else, so a missing integration
surfaces as an error instead of a guess.

---

## P9-3 — The memory path: Customer Agent's one optional dependency

The Customer Agent is the only specialist that reads the Phase 8 memory layer, and it does so
through the **request-scoped** long-term facade — not the process-scoped short-term one:

```mermaid
graph TD
    subgraph Proc["One Python process (the backend)"]
        CA["CustomerAgent (P9-3)"] -->|"tools.execute<br/>(the only data access path)"| REG["ToolRegistry<br/>get_customer · get_subscription<br/>history · check_service_status"]
        CA -->|"local import inside<br/>the recall step"| LTM["LongTermMemory(session).recall<br/>memory/long_term.py"]
        LTM --> REPO["CustomerMemoryRepository"]
        LTM -->|"on any DB error"| EMPTY["[] — recall returns empty,<br/>never raises (P8 rule)"]
    end
    REG --> DB[(SQLite / Postgres)]
    REPO --> DB
    style LTM fill:#e8f5e9
    style EMPTY fill:#fff3e0
```

| Concern | P9-3 answer |
|---|---|
| Access path | All structured data goes through `get_tool_registry().execute(...)` — the agent never writes SQL, so the P6 policy gate still applies |
| Memory failure | The `recall` call is wrapped in `try/except`; an outage empties `memory_notes`, the rest of the context still answers |
| Section degradation | Each tool result degrades independently (`subscription=None`, `prior_tickets=[]`) — one dead query cannot sink the node |
| Transaction | The facade receives the session from the caller (P8-2), so the agent joins the caller's transaction instead of opening a second one |

---

## P9-6 — The tool path: Resolution Agent's policy reads

The Resolution Agent plans actions **deterministically** and only asks the model for wording.
Approval flags come from one source — `ToolPolicy.describe` — never from the model:

```mermaid
graph TD
    IN["Diagnosis · Evidence · CustomerContext<br/>SeverityAssessment"] --> PA["plan_actions (deterministic)<br/>category → planned tools"]
    PA --> DESC["ToolPolicy.describe(name, args)"]
    DESC --> FLAG["approval_required —<br/>copied, never decided by the model"]
    IN --> DRAFT["call_structured → draft wording<br/>(model proposes text only)"]
    DRAFT --> VAL["validate_customer_output (N5)"]
    VAL -->|clean| PLAN["ResolutionPlan<br/>actions carry the policy stamps"]
    PLAN --> GATE["Phase 11 approval gate →<br/>registry.execute(name, args, approved=True)"]
    style DESC fill:#fff3e0
    style GATE fill:#e8f5e9
```

Execution itself is Phase 11's job, but the guarantees come from the P6 registry the plans will
later run through:

- **One door:** `ToolRegistry.execute(name, args, approved=False)` is the only way tool code
  runs; unknown tools are refused, approval-requiring tools refuse without `approved=True`.
- **Bounded:** each tool runs inside `asyncio.wait_for(spec.fn(**args), timeout=TOOL_TIMEOUT_SECONDS)`
  — tools are async stubs; a hung tool returns `ToolResult(ok=False)`, never a hung graph.
- **Never an exception:** any tool failure becomes `ToolResult(ok=False, error=...)`, so callers
  branch on a typed result instead of catching.

---

## P9-4 — The retrieval path: Knowledge Agent, no model at all

The Knowledge Agent reuses the P5/P8 retrieval stack entirely through its tools — the vector
store and the Redis retrieval cache sit behind `search_docs`, exactly as they did before the
agent layer existed:

```mermaid
graph LR
    KA["KnowledgeAgent (P9-4)"] -->|"tools.execute<br/>('search_docs', {query, top_k})"| REG["ToolRegistry"]
    REG --> RAG["rag/ retrieval (P5)<br/>hybrid: semantic + keyword, reranked"]
    RAG --> CACHE[("Redis retrieval cache<br/>rag:{mode}:{category}:{top_k}:{query}")]
    RAG --> VS[("vector store")]
    KA -->|"Jaccard token overlap<br/>vs previous_resolutions.json"| PC["PreviousCase ×≤3"]
    style KA fill:#e8f5e9
```

`cache_hit` is reported honestly from the same key the P8 facade writes; a retrieval outage
degrades to empty evidence lists and the risk gate sees the gap — the agent never raises.

---

## Physical layout — where the agents live

The agents are **not services**. They are imported by workflow nodes inside the one backend
process; there is nothing to deploy, health-check or scale independently:

```mermaid
graph TB
    subgraph Cloud["Production topology (unchanged from Phase 8)"]
        subgraph FEc["Frontend container"]
            FE[Next.js :3000]
        end
        subgraph BEc["Backend container — one Python process"]
            FAST["FastAPI :8000"]
            subgraph AGENTL["agents/specialists/ (library code)"]
                A1["Supervisor · Customer · Knowledge<br/>Troubleshooting · Resolution · Escalation"]
            end
            CORE["core/llm.py · guardrails.py<br/>rules.py · prompts.py"]
            MEM["memory/ · rag/ · tools/"]
            FAST --- AGENTL
            AGENTL --- CORE
            AGENTL --- MEM
        end
        PG[(Postgres / Supabase)]
        RD[(Redis :6379)]
        RL["LLM provider<br/>(fake until Phase 13)"]
    end
    FE -->|HTTPS · JWT| FAST
    MEM --> PG
    MEM -->|REDIS_URL| RD
    CORE --> RL
    style AGENTL fill:#f3e5f5
```

| Question | Answer |
|---|---|
| New containers? | None — the agents ship inside the backend image |
| New ports? | None |
| New env vars? | None — `LLM_PROVIDER` already existed; default `fake` |
| Scaling | Agents scale with the backend process; a stateless pure function needs no replica of its own |
| Offline behaviour | `DEMO_MODE` + `LLM_PROVIDER=fake` runs the entire agent layer with SQLite, `fakeredis` and zero network |

---

## End-to-end data flow — one ticket through six agents

```mermaid
graph TD
    T["Ticket text"] -->|"wrap_untrusted<br/>(SECURITY_PREAMBLE, N4)"| SUP
    subgraph P9["The six specialists (all in the backend process)"]
        direction TB
        SUP["Supervisor<br/>Classification · SeverityAssessment<br/>(rule floor raises, never lowers)"]
        CUS["Customer<br/>CustomerContext<br/>(tools + best-effort memory recall)"]
        KN["Knowledge<br/>KnowledgeFindings<br/>(evidence with chunk_ids + prior cases)"]
        TRB["Troubleshooting<br/>Diagnosis<br/>(model steps + playbook append)"]
        RES["Resolution<br/>ResolutionPlan<br/>(policy-stamped actions, grounded draft)"]
        ESC["Escalation<br/>RiskAssessment · EscalationDecisionModel<br/>(policy fires first; model only adds)"]
        SUP --> TRB
        CUS --> TRB
        KN --> TRB
        TRB --> RES
        KN --> RES
        CUS --> RES
        RES --> ESC
        SUP --> ESC
    end
    ESC --> RT["Phase 10 routing gate:<br/>auto-reply vs human hand-off<br/>(Phase 11 executes approved actions)"]
    style SUP fill:#e3f2fd
    style CUS fill:#e8f5e9
    style KN fill:#e8f5e9
    style TRB fill:#fff3e0
    style RES fill:#fff3e0
    style ESC fill:#fff3e0
    style RT fill:#f3e5f5
```

Read the colours: blue is the one agent that always runs; green are the two pure-data agents
(no model call); orange are the model-touching agents, each ring-fenced by rules, policy or
validation. Every arrow is a typed Pydantic model from
`backend/app/schemas/workflow.py` — nothing between agents is a dict or a prose string.

### Failure matrix — what degrades when infrastructure fails

| Infrastructure failure | What the agents do |
|---|---|
| LLM provider down / unimplemented | `call_structured` returns the rule-based `fallback`; the run continues |
| Redis down | Retrieval cache miss (slower, still correct); short-term memory recall degrades |
| Database down | Tool calls return `ToolResult(ok=False)`; customer context sections degrade to `None` / `[]`; memory recall returns `[]` |
| Vector store down | Knowledge returns empty evidence → `grounded=False` → reply withheld, risk gate sees the gap |
| One tool hangs | `asyncio.wait_for` bounds it; `ToolResult(ok=False)` after `TOOL_TIMEOUT_SECONDS` |
| Model hallucinates a field | `extra="forbid"` parse fails → `fallback` answer returned |

What Phase 9 leaves for later infrastructure phases: nothing to deploy and nothing new to
monitor — the agents reuse the existing health surface. The new operational concept is the
**LLM provider slot** (`LLM_PROVIDER`), which Phase 13 fills with a real provider behind the
same two functions; until then, the fake provider is the only honest answer, and every agent
already degrades without it.