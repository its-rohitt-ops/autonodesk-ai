# Phase 9 — Project System Design Evolution

*How the CloudDesk system design evolves through P9-1 → P9-8, from "workflow nodes call functions directly" to six specialist agents that speak one typed vocabulary, propose wording only, and never decide policy.*

> Phase 9 is the agent phase. Its starting point is a platform where the workflow calls
> individual functions and there is no agent layer at all; its ending point is a layer of six
> stateless specialists — Supervisor, Customer, Knowledge, Troubleshooting, Resolution,
> Escalation — each returning a typed Pydantic contract, each degrading instead of crashing,
> and each leaving policy decisions to the deterministic rules built in Phases 7 and 8.

---

## Starting point — what exists before Phase 9

After Phases 1–8 the platform has a secured API, persistence, identity, a knowledge pipeline, a
guarded tool registry, deterministic rules, four safety guards, and two-tier memory. But nothing
ties them together as agents:

```mermaid
graph LR
    subgraph Before["The state before Phase 9"]
        T[Ticket] --> W[Workflow skeleton]
        W -->|calls functions directly| F1[rule_category]
        W -->|calls functions directly| F2[search_docs]
        W -->|calls functions directly| F3[recall_customer]
        W -.->|no agent layer| X[No typed contracts<br/>No structured LLM calls<br/>No per-agent failure policy]
    end
    W1[Any node can return prose<br/>or a dict or anything]
    W2[An LLM outage crashes<br/>the whole run]
    W3[Nothing distinguishes<br/>model opinion from policy]
    style Before fill:#ffebee
```

The problems this phase must solve (PLAN_PHASE Phase 8 / CLAUDE.md §7):

1. **F2/F3/F11** — classification, severity and summary must be typed answers, not strings.
2. **F4–F10** — context, knowledge, diagnosis, plan, escalation each need one owner.
3. **F14** — a provider failure must degrade to a deterministic answer, never kill the graph.
4. **§7.2/§7.4** — the model proposes wording only; severity floor, escalation and approvals stay
   with rules and `ToolPolicy`.

Design decisions taken up front:

1. **One contract module** — every agent output lives in `backend/app/schemas/workflow.py`, all
   with `extra="forbid"`, so a field the model invented fails at the boundary.
2. **One LLM door** — every model call goes through `call_structured()` with a deterministic
   `fallback`; agents never import a provider SDK.
3. **Stateless agents** — the Phase 10 graph owns state; each specialist is a pure function of
   its arguments and returns typed data, never writes SQL, never calls tools directly except
   through the registry.
4. **Untrusted text stays wrapped** — ticket text reaches the model only via `wrap_untrusted`.

---

## P9-1 — Workflow schemas + Fake LLM provider

### Simplest design that works

Let each agent return a plain dict; let the workflow assemble whatever it wants.

```mermaid
graph LR
    A1[Agent A] -->|dict| W[Workflow]
    A2[Agent B] -->|dict| W
    W -->|keys might be missing| OUT[Reply]
    style W fill:#ffebee
```

### Why that is not enough

| Gap | Consequence |
|---|---|
| No schema | A missing key surfaces three nodes later, not at the boundary |
| No `extra="forbid"` | A model-invented field is silently carried into the reply (N5) |
| No fake provider | Tests need a real API key; CI cannot run the agents offline |
| No fallback | One provider hiccup fails the whole ticket (F14) |

### The design we built

Two pieces: a contract module and an offline LLM door.

```mermaid
graph TD
    subgraph CONTRACTS["P9-1 design (built): backend/app/schemas/workflow.py"]
        direction TB
        B["_Model base<br/>extra=forbid · populate_by_name"]
        B --> SUP["Supervisor outputs:<br/>Classification · SeverityAssessment<br/>TicketSummaryModel"]
        B --> CUS["Customer outputs:<br/>CustomerFacts · SubscriptionFacts<br/>PriorTicket · CustomerContext"]
        B --> KN["Knowledge outputs:<br/>Evidence · PreviousCase<br/>KnowledgeFindings"]
        B --> TR["Troubleshooting output:<br/>Diagnosis"]
        B --> RE["Resolution outputs:<br/>PlannedAction · ResolutionPlan"]
        B --> ES["Escalation outputs:<br/>EscalationDecisionModel · RiskAssessment"]
        B --> ST["AgentState (TypedDict)<br/>what Phase 10 threads through the graph"]
    end
    subgraph LLMDOOR["P9-1 design (built): backend/app/core/llm.py"]
        direction TB
        CS["call_structured(prompt, response_model, fallback)"]
        CS --> FL[FakeLLM — offline, deterministic]
        CS -->|provider error| FB[return the deterministic fallback]
    end
    style B fill:#e3f2fd
    style FB fill:#fff3e0
```

Properties worth defending:

- **Twelve typed contracts, one vocabulary.** Output models (what `call_structured` must
  produce) and state models (what nodes read/write) sit side by side; Phase 10's `AgentState`
  is a `TypedDict` because graph state is mutated key-by-key, while wire formats stay Pydantic.
- **`extra="forbid"` everywhere** — a hallucinated field is a parse error, not a silent bug.
- **The FakeLLM answers structurally** — it produces valid `Classification`, `SeverityAssessment`
  and `EscalationDecisionModel` objects (with severity kept LOW and `escalation_required=False`,
  because rules own those decisions), so the full agent layer runs in tests with no network.
- **The fallback is the safety net** — `call_structured` catches provider failure and returns
  the deterministic rule-based answer; the graph never sees an exception from a model outage.

```mermaid
graph LR
    subgraph Flow["Typed data flow between agents (the Phase 9 contract)"]
        direction LR
        S[Supervisor] -->|Classification · SeverityAssessment| TS[Troubleshooting]
        C[Customer] -->|CustomerContext| TS
        K[Knowledge] -->|KnowledgeFindings| TS
        TS -->|Diagnosis| R[Resolution]
        K -->|Evidence| R
        C --> R
        R -->|ResolutionPlan| E[Escalation]
        S -->|SeverityAssessment| E
        R -->|ResolutionPlan| RT[Risk gate]
        E -->|EscalationDecisionModel · RiskAssessment| W[Phase 10 graph]
    end
    style W fill:#e8f5e9
```

---

## P9-2 — Support Supervisor Agent

### Simplest design that works

Ask the model: "classify this, rate the severity, write a summary" — trust all three.

```mermaid
graph TD
    M[LLM opinion] --> C[category]
    M --> S[severity]
    M --> SUM[summary]
    style M fill:#ffebee
```

### The design we built

One specialist (`agents/specialists/supervisor.py`), three nodes, and the Phase 7 rulebook
wired in as floor and fallback:

```mermaid
graph TD
    subgraph P92["P9-2 design (built): SupportSupervisorAgent"]
        direction TB
        TT[understand_ticket] --> CAT["rule_category fallback<br/>LLM Classification via call_structured<br/>(10 categories + summary + confidence)"]
        AS[assess_severity] --> FL["rule_severity(text, model_severity)<br/>one-way ratchet: raises only"]
        TSUM[ticket_summary] --> SUM["TicketSummaryModel<br/>(durable summary + tags, F11)"]
    end
    FL --> OUT2[SeverityAssessment]
    style FL fill:#fff3e0
```

The interaction that makes severity trustworthy:

```mermaid
graph LR
    M[Model says: low] --> R{rule_severity<br/>keyword floor}
    R -->|floor: critical<br/>(data loss)| RAISE[raised to critical]
    R -->|no floor match| KEEP[kept as-is]
    M2[Model says: critical] --> R2{floor}
    R2 -->|floor: low| KEEP2[NOT lowered —<br/>the ratchet only goes up]
    style RAISE fill:#ffebee
    style KEEP2 fill:#e8f5e9
```

- **The rule floor raises, never lowers** (CLAUDE.md §7.2) — a breezy customer cannot talk a
  real incident down, exactly the Phase 7 guarantee, now owned by an agent.
- **Keyword rules are the fallback, not the primary** — the model classifies normally; a
  provider failure returns the deterministic keyword answer, so the graph always moves on.
- **Injection is scanned first** — `scan_for_injection` runs on ticket text before it reaches
  `wrap_untrusted`, per the P7 guards.

---

## P9-3 — Customer Agent

### Simplest design that works

Let the workflow query five tables itself and glue the results into the prompt.

```mermaid
graph TD
    W[Workflow node] --> Q1[(customers)]
    W --> Q2[(subscriptions)]
    W --> Q3[(tickets)]
    W --> Q4[(workspaces)]
    W --> Q5[(customer_memory)]
    style W fill:#ffebee
```

### The design we built

One node (`customer_context`), five data sources, **no LLM call at all** — every field is a
database fact, so a model would only add latency and a failure mode.

```mermaid
graph TD
    subgraph P93["P9-3 design (built): CustomerAgent.run(customer_id)"]
        direction TB
        R[CustomerAgent] -->|get_customer| CF[CustomerFacts<br/>plan · is_enterprise · region]
        R -->|get_subscription| SF[SubscriptionFacts<br/>seats · mrr · quota]
        R -->|workspace names| WS["workspace names list"]
        R -->|get_ticket_history| PT["PriorTicket ×≤10<br/>(HISTORY_LIMIT = 10)"]
        R -->|long_term.recall| MN[memory_notes<br/>wrapped in try/except]
        R -->|incident titles| INC[open service incidents]
        CF & SF & WS & PT & MN & INC --> CC[CustomerContext]
    end
    style CC fill:#e3f2fd
```

Design properties:

- **Tools are the only access path** (CLAUDE.md §4.2) — the agent goes through
  `get_tool_registry().execute(...)`, never SQL; the registry's policy still applies.
- **Memory recall is best-effort** — the `recall` call is wrapped in `try/except`; a memory
  outage empties `memory_notes`, it does not fail the ticket (the P8 "read is gentle" rule).
- **Every section degrades independently** — one failed tool degrades that section
  (`subscription=None`, `prior_tickets=[]`), while the rest of the context still answers.

---

## P9-4 — Knowledge Agent

### Simplest design that works

Ask the model "what articles might help?" and quote whatever it remembers.

```mermaid
graph LR
    M[LLM memory] -->|invented citations| R[Reply]
    style M fill:#ffebee
```

### The design we built

One node (`knowledge_retrieval`), two deterministic jobs, no LLM call:

```mermaid
graph TD
    subgraph P94["P9-4 design (built): KnowledgeAgent.run"]
        direction TB
        T[Ticket text + category] -->|"search_docs tool<br/>(hybrid: semantic + keyword, reranked)"| EV["Evidence ×TOP_K=5<br/>chunk_id · article_slug · score · mode"]
        T -->|Jaccard token overlap<br/>stopwords removed| J{"similarity ≥<br/>MIN_SIMILARITY = 0.1?"}
        J -->|yes| PC["PreviousCase ×≤3<br/>(resolved cases only,<br/>from sample_data/previous_resolutions.json)"]
        J -->|no| DROP[discarded as noise]
        EV --> KF[KnowledgeFindings<br/>+ mode · cache_hit]
        PC --> KF
    end
    style KF fill:#e3f2fd
```

- **Citations are structural** — every `Evidence` requires a `chunk_id`; a reply quoting it is
  checkable, and the resolution agent later refuses to send an ungrounded draft (N5).
- **Similarity is recomputable by hand** — Jaccard overlap of token sets, not a model score:
  a similarity a human can verify is auditable; a model's number is not.
- **Retrieval reuses Phase 8** — `search_docs` hits the same Redis retrieval cache
  (`rag:{mode}:{category}:{top_k}:{query}`), so `cache_hit` is reported honestly.
- **Failure degrades to empty evidence** — the node never raises on a retrieval outage; it
  returns empty lists and lets the risk gate see the gap.

---

## P9-5 — Troubleshooting Agent

### Simplest design that works

One prompt: "diagnose this ticket", model returns free text.

```mermaid
graph LR
    M[LLM free text] --> D[Diagnosis?]
    style M fill:#ffebee
```

### The design we built

One node (`troubleshooting`), one LLM call, deterministic enrichment that can only *add*:

```mermaid
graph TD
    subgraph P95["P9-5 design (built): TroubleshootingAgent.run"]
        direction TB
        IN["inputs: ticket text<br/>CustomerContext · KnowledgeFindings"] --> CS["call_structured → Diagnosis<br/>(probable_causes + steps list)"]
        CS -->|provider failure| FB[fallback = playbook-only diagnosis]
        CS --> PB["+ CATEGORY_PLAYBOOKS steps<br/>(10 categories, appended after<br/>the model's steps — never replaces)"]
        FB --> PB
        PB --> OUT[Diagnosis<br/>steps = plain list;<br/>numbering is the consumer's job]
    end
    style PB fill:#e8f5e9
    style OUT fill:#e3f2fd
```

- **Steps are a list, not text** — the UI renders `1., 2., …` from list order; the model never
  formats numbers itself and cannot renumber inconsistently (a stated project rule).
- **The playbook is a safety net, not an overrule** — rules add a category-specific step so a
  model miss cannot leave the run empty; they never delete or reorder a model's steps.
- **Context feeds the diagnosis** — enterprise plan, prior tickets and retrieved evidence are
  in the prompt (wrapped via `wrap_untrusted`), so the diagnosis is grounded, not generic.
---

## P9-6 — Resolution Agent

### Simplest design that works

Let the model propose actions and decide whether they need approval.

```mermaid
graph LR
    M[LLM] -->|invented actions| PA[PlannedAction]
    M -->|invented approval flags| AG[Approval gate]
    style M fill:#ffebee
```

### The design we built

One node (`resolution_planning`) with three honesty rules baked in:

```mermaid
graph TD
    subgraph P96["P9-6 design (built): ResolutionAgent"]
        direction TB
        IN["inputs: Diagnosis · KnowledgeFindings<br/>CustomerContext · SeverityAssessment"] --> PA["plan_actions (deterministic)<br/>_CATEGORY_ACTION map + _PLANNABLE_TOOLS<br/>approval_required copied from<br/>ToolPolicy.describe — never from the model"]
        IN --> DR["_draft_reply (one LLM call)<br/>model proposes wording only"]
        DR --> G{"evidence present?"}
        G -->|no| WIT["grounded = False<br/>reply withheld from customer"]
        G -->|yes| VAL["validate_customer_output (N5)"]
        VAL -->|violation| BLANK[reply blanked +<br/>plan flagged for risk gate]
        VAL -->|clean| PLAN[ResolutionPlan<br/>summary · customer_reply ·<br/>internal_notes · actions · grounded]
        PA --> PLAN
    end
    PLAN --> GATE[Approval gate<br/>(Phase 11 executes)]
    style PA fill:#fff3e0
    style GATE fill:#e8f5e9
```

Three rules that keep the plan honest (from the module docstring):

1. **Approval is policy, not opinion** — every `PlannedAction.approval_required` is copied from
   `ToolPolicy.describe`; a confident reply cannot argue the gate away.
2. **The reply must be grounded** — with no retrieved evidence the draft is marked
   `grounded=False` and withheld rather than sent with invented citations (N5).
3. **The reply is validated** — `validate_customer_output` runs before the plan leaves the
   node; a violation blanks the customer reply and flags the plan for the risk gate.

Deterministic mapping (copied from the code): `billing → create_refund_request`,
`storage_quota → reset_demo_setting`, plus `update_ticket` — the plan always offers
`update_ticket`, and consequential actions only for their categories.

---

## P9-7 — Escalation Agent

### Simplest design that works

Ask the model whether to escalate and trust it.

```mermaid
graph LR
    M[LLM] -->|can cancel a policy escalation<br/>if the customer sounds calm| D[Escalation?]
    style M fill:#ffebee
```

### The design we built

Two nodes (`risk_check`, `escalation`), with **policy always winning**:

```mermaid
graph TD
    subgraph P97["P9-7 design (built): EscalationAgent"]
        direction TB
        RC[risk_check] --> R1["high if: any action needs approval<br/>· a policy rule fired<br/>· severity critical<br/>· injection detected<br/>· output validation failed"]
        R1 --> RA[RiskAssessment]
        ESC[escalation] --> PD{escalation_decision<br/>policy rules, P7-1}
        PD -->|rule fires| FIX["decision fixed<br/>model NOT even asked<br/>team mapped via _TEAM_MAP"]
        PD -->|no rule| MO["model opinion (grey area only)<br/>can only ADD an escalation,<br/>never cancel one"]
        FIX --> DEC[EscalationDecisionModel]
        MO --> DEC
    end
    DEC --> RT[Phase 10 routing:<br/>auto-reply vs human hand-off]
    style PD fill:#fff3e0
    style FIX fill:#e8f5e9
```

- **The fake provider always answers `False`** — deliberately: the fake stands in for "a model
  with no opinion", and the policy rules own the escalation decision (a stated project rule).
- **`_TEAM_MAP` bridges two vocabularies** — rule names ("billing disputes", "security team")
  map to the schema's five `EscalationTeam` values (`billing`, `security`,
  `account_deletion`, `data_recovery`, `engineering`).
- **Risk is a conjunction of red flags** — five independent signals, any one of which forces
  `high`; the graph's routing then reads one typed object instead of re-deriving the logic.

---

## P9-8 — Evaluation cases

### Simplest design that works

Eyeball a few tickets and declare the agents "smart enough".

### The design we built

`datasets/eval_cases.json` — 13 typed cases (`eval-001` … `eval-013`) spanning 9 of the 10
categories, each with the expectations the agents must meet:

```mermaid
graph LR
    subgraph CASE["One eval case (fields)"]
        direction TB
        I["input: subject · body · channel"]
        E["expectations: expected_category ·<br/>expected_severity ·<br/>expected_escalation ·<br/>expected_grounded"]
    end
    CASE --> RUN["Phase 11 evaluation runner<br/>(replays cases through the agents)"]
    RUN --> SCORE[category accuracy · severity<br/>escalation recall · grounding rate]
    style E fill:#e3f2fd
```

- **Expectations are deterministic facts** — category, severity floor, escalation and grounding
  are all checkable without an LLM judge, because the agents themselves are deterministic or
  rule-floored.
- **Coverage is deliberate** — security and billing cases pin `expected_escalation: true`;
  routine cases pin it `false`; at least one case exists per risk signal from P9-7.

---

## Final design — the Phase 9 end state

```mermaid
graph TD
    T[Ticket text] -->|wrap_untrusted| S

    subgraph AGENTS["The specialist agent layer (Phase 9)"]
        direction TB
        S["SupportSupervisor (P9-2)<br/>understand_ticket · assess_severity<br/>ticket_summary"]
        C["CustomerAgent (P9-3)<br/>no LLM · tools + memory"]
        K["KnowledgeAgent (P9-4)<br/>no LLM · hybrid retrieval + Jaccard"]
        TR["TroubleshootingAgent (P9-5)<br/>model + playbook enrichment"]
        R["ResolutionAgent (P9-6)<br/>deterministic plan · grounded reply"]
        E["EscalationAgent (P9-7)<br/>policy wins · risk gate input"]
    end

    subgraph BASE["The bases every agent stands on"]
        direction LR
        SCH["schemas/workflow.py (P9-1)<br/>12 typed contracts"]
        LLM["core/llm.py (P9-1)<br/>FakeLLM · call_structured<br/>+ deterministic fallback"]
        RULE["rules.py (P7-1)<br/>category · severity floor<br/>escalation policy"]
        REG["ToolRegistry (P6)<br/>policy-guarded tools"]
        MEM["memory (P8)<br/>recall notes"]
    end

    S -->|Classification · Severity| TR
    C -->|CustomerContext| TR
    K -->|KnowledgeFindings| TR
    TR -->|Diagnosis| R
    K -->|Evidence| R
    R -->|ResolutionPlan| E
    S -->|SeverityAssessment| E
    E -->|RiskAssessment<br/>EscalationDecisionModel| G[Phase 10 graph<br/>+ Phase 11 approval]

    EVAL["eval_cases.json (P9-8)<br/>13 cases · deterministic expectations"] -.->|replays| AGENTS

    style S fill:#e3f2fd
    style C fill:#e8f5e9
    style K fill:#e8f5e9
    style TR fill:#fff3e0
    style R fill:#fff3e0
    style E fill:#fff3e0
    style SCH fill:#f3e5f5
```

Read the colours: blue is the one agent that always runs; green are the two pure-data agents
(no model call at all); orange are the three that touch the model — and each of them keeps the
model to wording, with floors, playbooks, policy and validation around it.

What Phase 9 hands to later phases:

| Piece | Consumed by |
|---|---|
| `AgentState` + all 12 contracts | P10 graph node wiring (F1–F11) |
| Six agent classes (stateless) | P10 graph nodes call them directly |
| `RiskAssessment` + `EscalationDecisionModel` | P10 routing gate; P11 approval |
| `ResolutionPlan.actions` (policy-stamped) | P11 `execute_actions` after approval |
| `datasets/eval_cases.json` | P11 evaluation runner |
| `call_structured` fallback path | P12 observability (degradation metrics) |

The phase closes the contract: **the model proposes, the contracts enforce, the rules decide,
and every agent degrades instead of crashing** — and Phase 10 (the graph) is unblocked.