# Phase 6 — Project System Design Evolution

*How the CloudDesk system design evolves through the Tools and Mocks phase (P6-1 → P6-4), from "hard-coded if-statements in agent code" to a guarded tool registry with mocked integrations.*

> Phase 6 is unusual: most of its value is in what it **prevents** — unguarded writes, unapproved refunds, direct calls to external services from agent code. Every diagram below shows one layer of the guard structure being added, and each sub-task's design is a strict superset of the previous one.

---

## Starting point — what exists before Phase 6

After Phases 1–5 the system has a secured API, persisted tickets, a repository layer, and a working knowledge pipeline. But there is **no concept of "the AI doing something."** The obvious wrong design — letting agent code call repositories and LLM-returned action names directly — creates three problems the phase must solve:

```mermaid
graph LR
    subgraph Wrong["The naive design (rejected)"]
        AG[Agent code] -->|direct call| R1[Repositories]
        AG -->|direct call| EXT[External services<br/>email / billing]
        LLM[LLM output] -->|"tool name as a string"| AG
    end
    W1[No single enforcement point<br/>for safety rules]
    W2[No timeout / error contract]
    W3[Tests need real<br/>external accounts]
    style Wrong fill:#ffebee
```

Design decisions taken up front (CLAUDE.md §4.2 and §7.4):

1. Tools live in `backend/app/tools/` and are **only** reachable through a registry — the layering table says tools "must not bypass the registry."
2. Consequential actions need human approval (F9) — enforced in code, not in prompts.
3. All external integrations are mocks (non-goal: no real emails or refunds), built against **Protocols** so a real adapter slots in later without touching callers.

---

## P6-1 — Tool registry and policy

### Beginning of the sub-task: the naive design

The first idea is a dictionary of tool functions plus an `if` in front of the dangerous ones. The problem: the `if` lives at each call site, so a new tool forgets the check, a typo bypasses it, and a crash inside a tool propagates into the workflow.

### The design we built

Two small modules with **one** responsibility each:

```mermaid
graph TD
    subgraph P6_1["P6-1 design (built)"]
        REG["ToolRegistry<br/>backend/app/tools/registry.py"]
        POL["ToolPolicy + default_policy()<br/>backend/app/tools/policy.py"]
        SPEC["ToolSpec<br/>name, description, fn"]
        RES["ToolResult<br/>ok / data / error"]
        CALLER[Caller<br/>later: workflow nodes] -->|"execute(name, args, approved=)"| REG
        REG -->|asks| POL
        POL -->|frozen ToolPolicyEntry<br/>requires_approval · writes · known · reason| REG
        REG --> SPEC
        REG --> RES
    end
    style POL fill:#fff3e0
```

The contract the registry enforces, in order:

| Step | Rule | Naive-design failure it fixes |
|---|---|---|
| 1. Known? | Unknown tool → `ok=False` (and still needs approval) | LLM inventing a tool name |
| 2. Approved? | `requires_approval` and not `approved=True` → refused with reason | Unapproved money/account actions |
| 3. Time-bound | `asyncio.wait_for(..., TOOL_TIMEOUT_SECONDS)` | One stuck tool hanging the workflow |
| 4. Total | Any exception → `ToolResult(ok=False, error=...)` | Tool crash taking down the caller |

`ToolPolicy` is a frozen dataclass map: the verdict about a tool is **data**, testable without running the tool. `default_policy()` covers the five read tools, `update_ticket`, `create_escalation`, and the two approval-gated tools; anything absent from the map is treated as "known=False, requires approval" — **the default is refusal, never permission**.

The shared registry is lazily built (`get_tool_registry()`), and its first construction imports `support_tools` and `write_tools` for their registration side effect — so wiring up new tool modules is one import, no config.

---

## P6-2 — Read-only support tools

### Beginning of the sub-task: the naive design

The alternative is letting the Knowledge Agent query repositories directly (it already has them via DI). Rejected: investigation actions must be *inspectable and governed* like everything else — the same tool name must mean the same thing whether the caller is the Knowledge Agent, the Troubleshooting Agent, or a test.

### The design we built

Five async functions, each a thin, named wrapper over existing services/repositories — **no new business logic**:

```mermaid
graph TD
    subgraph P6_2["P6-2 design (built) — support_tools.py"]
        T1[get_customer] --> CUST[CustomerRepository]
        T2[get_subscription] --> SUB[SubscriptionRepository]
        T3[get_ticket_history] --> TICK[TicketRepository]
        T4[search_docs] --> KS[knowledge_service<br/>the Phase 5 pipeline]
        T5[check_service_status] --> INC[IncidentRepository<br/>→ operational / degraded / outage]
    end
    REG2[ToolRegistry] -.register at import.--> T1
    REG2 -.register at import.--> T2
    REG2 -.register at import.--> T3
    REG2 -.register at import.--> T4
    REG2 -.register at import.--> T5
    style KS fill:#e3f2fd
```

Design points:

- **Tools raise, the registry converts.** Each tool lets exceptions propagate (missing record → a clear error); the registry's total-error contract turns them into `ok=False`. Tools stay simple; error handling lives in exactly one place.
- **Sessions are short-lived.** Each tool opens a `Session(get_sync_engine())` per call — the same pattern as the API layer — so no session outlives a request.
- **`search_docs` delegates, never duplicates.** It calls the Phase 5 `knowledge_service.search_knowledge`, which returns `{results, mode, took_ms}`. The knowledge pipeline is one implementation used by both the HTTP API and the tool.
- **Registration by side effect.** Importing the module registers all five tools; `tests` can reset the registry (`reset_tool_registry()`) and rebuild in isolation.

---

## P6-3 — Approval-gated write tools

### Beginning of the sub-task: the naive design

The tempting design for the refund tool: "the AI decides the refund is fair, call the billing mock, done." Every layer of the spec says no — F9 (human approval for consequential actions), N5 (output validation), and the metric "refund approvals per week (never zero-touch)."

### The design we built

Four write tools, split by blast radius:

```mermaid
graph TD
    subgraph P6_3["P6-3 design (built) — write_tools.py"]
        UT[update_ticket<br/>status + summary] --> DB1[(tickets table)]
        CE[create_escalation<br/>named team, safe direction] --> DB2[(escalations + ticket status)]
        RS[reset_demo_setting<br/>ACCOUNT state → approval] --> DB3[(workspaces)]
        RF[create_refund_request<br/>MONEY-adjacent → approval] --> DB4[(resolution_actions<br/>status=pending_approval)]
    end
    GATE{ToolPolicy<br/>requires_approval?} -->|no| UT
    GATE -->|no| CE
    GATE -->|approved=True only| RS
    GATE -->|approved=True only| RF
    style RF fill:#ffebee
    style RS fill:#ffebee
```

The decisions that shaped it:

1. **`create_escalation` is deliberately approval-free.** Escalating hands the problem to a human — the safe direction. Requiring approval to escalate would slow help down.
2. **`update_ticket` rejects `waiting_on_approval` status.** The tool cannot mutate a ticket while its workflow is paused for a human decision — the approval flow owns that ticket at that moment.
3. **`create_refund_request` writes a request, never money.** It inserts one `ResolutionAction` row (`action_type="create_refund_request"`, `requires_approval=True`, `status="pending_approval"`). Execution happens later through the *same registry* with `approved=True` (Phase 11 wires that path). A test proves the negative half: **unapproved call → zero rows written.**
4. **The refund exemption is config, not code.** `APPROVAL_REQUIRED_FOR_REFUNDS=true` and `MAX_REFUND_WITHOUT_APPROVAL=0.0` by default — the policy consults settings, so ops can tighten or (carefully) loosen without a deploy of logic.

---

## P6-4 — Mock integrations

### Beginning of the sub-task: the naive design

Two rejected options: (a) import a real SDK (stripe, sendgrid) behind a flag — the flag gets forgotten, tests need keys; (b) put `if DEMO_MODE:` checks everywhere — every call site grows a branch.

### The design we built

Three files, one per concern — a **contract**, a **fake**, and a **directory**:

```mermaid
graph TD
    subgraph P6_4["P6-4 design (built) — integrations/"]
        P[protocols.py<br/>@runtime_checkable Protocol × 4<br/>EmailService · ChatService<br/>BillingService · WorkspaceAdminService]
        M[mock/services.py<br/>in-memory adapters<br/>record every call, answer instantly]
        F[factory.py<br/>get_email_service / get_chat_service<br/>get_billing_service / get_workspace_admin_service]
        CALLER[Callers<br/>reply delivery, refund execution] -->|only knows the Protocol| F
        F -->|returns today| M
        M -.implements.-> P
        F -.->|later: real adapter<br/>only here changes| REAL[Real SDK adapter]
    end
    style REAL stroke-dasharray: 5 5
```

- **Protocol, not ABC.** `typing.Protocol` means the mock needs no base class and no import from the mock module — a real SDK wrapper satisfies the shape by duck-typing alone. `@runtime_checkable` lets tests assert `isinstance(mock, EmailService)` today.
- **The mocks record.** `MockEmailService.sent` is a list; tests assert on what *would have been* sent. That is how "reply was delivered" becomes checkable with no mail server.
- **The factory is the only swap point.** Every getter currently returns a module-level mock instance. Phase 14+ replaces one function body per service — callers, tools and workflow code do not change.

---

## End-of-phase design view

The complete Phase 6 component map, showing the guard structure and where each layer sits relative to the layering rules (CLAUDE.md §4.2: tools must not bypass the registry; core must not import integrations):

```mermaid
graph TB
    subgraph Future["Later phases"]
        WF[Workflow nodes<br/>Phase 9-11]
        UI[Approval UI<br/>Phase 11/13]
    end
    subgraph Tools["backend/app/tools/"]
        REG[ToolRegistry<br/>the single door]
        POL[ToolPolicy<br/>the rulebook]
        RT[support_tools.py × 5]
        WT[write_tools.py × 4]
    end
    subgraph Data["backend/app/repositories/"]
        REPO[(repositories)]
    end
    subgraph Integrations["integrations/"]
        PROT[protocols.py]
        MOCK[mock/services.py]
        FAC[factory.py]
    end
    WF --> REG --> POL
    REG --> RT --> REPO
    REG --> WT --> REPO
    WT -.pending approval.-> UI
    WF -.dials shapes only.-> FAC --> MOCK -.implements.-> PROT
    style REG fill:#e8f5e9
    style POL fill:#fff3e0
```

What Phase 6 delivers against the spec:

| Requirement / rule | How Phase 6 satisfies it |
|---|---|
| F9 consequential actions need approval | Policy gate in the registry; unapproved refund writes nothing (test) |
| §4.2 tools must not bypass the registry | Registry is the only `execute` path; unknown tools refused |
| F14 runs offline in DEMO_MODE | Mocks: no network, no keys, no SDK imports anywhere |
| N-failure isolation | Tool exceptions and timeouts become `ok=False`, never crashes |
| Upgrade path | Real integrations replace one factory function per service |

---

## Design evolution summary

| Stage | Design before | Design after | The change that mattered |
|---|---|---|---|
| Start | Direct calls from agent code | *(rejected)* | Safety at call sites cannot be trusted |
| P6-1 | Loose functions | Registry + frozen policy, total error contract | One door; default-deny for unknown tools |
| P6-2 | Repositories queried ad hoc | Five thin read tools over existing services | Investigation becomes governed, inspectable |
| P6-3 | Refund = code path | Refund = pending-approval data row | Money never moves zero-touch; escalation stays free |
| P6-4 | `if DEMO_MODE` branches / SDK imports | Protocol + recording mocks + factory | Offline demo today, real adapters = one file |