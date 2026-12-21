# Phase 6 — Interview Q&A: Tools and Mocks

*Every likely interview question about the Phase 6 components (tool registry, policy, read tools, write tools, mock integrations), with answers grounded in what was actually built.*

---

## Section 1 — The big picture

### Q1. What is Phase 6 and why does it exist?

Phase 6 builds the layer that lets the AI **act**, safely. Earlier phases gave the platform an API, persistence and a knowledge pipeline; Phase 6 defines the nine actions the AI may ever perform, the single gated path they all travel through, and mock implementations of the external services the product would one day call. Its core requirement (F9) is that consequential actions — money, account changes — need human approval, enforced in code rather than in prompts.

### Q2. Why not just let the agents call repository functions directly?

Three reasons. First, **enforcement**: safety rules scattered across call sites get forgotten; a single registry door applies them to every tool, including tools written later. Second, **isolation**: a tool's failure becomes a data result (`ok=False`) instead of an exception that can crash the workflow. Third, **inspectability**: every action has a name, a policy entry and a timeout, so the UI and audit trail can show exactly what was attempted. The layering rules in the spec make this explicit — tools "must not bypass the registry."

### Q3. What does "default-deny" mean in your design?

The policy table maps known tools to their verdicts. Anything **not** in the table is treated as unknown: it requires approval *and* is still not found. So a hallucinated or newly-added-but-unregistered tool name is refused by default. Permission is something a tool must earn by being registered and classified — never something it inherits.

### Q4. How is approval different from authorisation?

Authorisation (Phase 3) decides *who may call the API* — viewer/agent/admin roles. Approval (Phase 6) decides *whether a specific action may execute* — even an authorised agent's refund needs a human "yes" recorded as data. One is identity; the other is a per-action gate. Both must pass.

---

## Section 2 — The registry (`backend/app/tools/registry.py`)

### Q5. Walk me through what happens on `registry.execute(name, args, approved=False)`.

Four checks, in order: (1) is the name **registered**? Unknown → refuse with an error result. (2) Does the policy entry **require approval** and is `approved` false? → refuse with the policy's reason. (3) Run the function under `asyncio.wait_for(..., TOOL_TIMEOUT_SECONDS)`. (4) Wrap everything so any exception — tool error, timeout — becomes `ToolResult(ok=False, error=...)`. Success returns `ToolResult(ok=True, data=...)`.

### Q6. Why a timeout on every tool?

Tools touch the database and (eventually) external services. Without a deadline, one stuck call hangs the whole workflow node — and a LangGraph run holds its ticket. The timeout converts "stuck" into a failed result the workflow can reason about and the user can see. It is read from settings, so ops can tune it without code changes.

### Q7. Why does the registry convert exceptions instead of letting them propagate?

Because a tool failure is an **expected condition** in an AI system: a missing record, a dead DB connection, a bad argument from a model. If exceptions propagated, every caller would need try/except around every call and one bad tool could take down a workflow run. Central conversion means the failure is data: logged, stored, and shown in the UI — never a crash.

### Q8. How do tools get into the registry?

By **import side effect**. Each tool module calls `register(...)` at module level. `get_tool_registry()` lazily builds the shared registry and, on first construction, imports `support_tools` and `write_tools` so their registrations run. Tests call `reset_tool_registry()` to rebuild in isolation — no global state leaks between tests.

### Q9. What is `ToolResult` and why a uniform shape?

A frozen pair: either `ok=True` with `data`, or `ok=False` with `error`. Uniformity means callers (later the workflow nodes) write one pattern — "did it work?" — regardless of which of the nine tools ran. It also makes the tool boundary LLM-friendly later: a failed result is text the agent can read and react to.

---

## Section 3 — The policy (`backend/app/tools/policy.py`)

### Q10. What is in the policy table?

One frozen `ToolPolicyEntry` per tool with four fields: `requires_approval`, `writes`, `known`, and a `reason` string. Reads (`get_customer`, `get_subscription`, `get_ticket_history`, `search_docs`, `check_service_status`) require no approval. `update_ticket` writes but needs no approval (bookkeeping). `create_escalation` writes and needs no approval — deliberately. `reset_demo_setting` and `create_refund_request` require approval. Unknown tools get the strictest entry.

### Q11. Why doesn't `create_escalation` need approval?

Because escalation is the **safe direction**: it hands the problem to a human team (security, data-loss, billing disputes). Gating the safe path behind approval would slow help down and could cause an agent to avoid escalating. The design rule: approval guards actions that can *harm* (money, account state); it never delays actions that seek *humans*.

### Q12. How does the refund exemption work?

The policy consults two settings: `APPROVAL_REQUIRED_FOR_REFUNDS` (default true) and `MAX_REFUND_WITHOUT_APPROVAL` (default 0.0). With the defaults, every refund requires approval. The exemption is config, not code, so tightening or carefully loosening it is an ops decision — and the platform's default posture is "never zero-touch."

### Q13. Why a frozen dataclass for policy entries?

Two reasons. Immutability: nothing at runtime can quietly flip `requires_approval` — the verdict is fixed data, and a test even asserts the freeze (`FrozenInstanceError`). Testability: the policy can be inspected and asserted without executing any tool; the same table the registry enforces is what an introspection route will show in the UI later.

---

## Section 4 — Read tools (`backend/app/tools/support_tools.py`)

### Q14. What are the five read tools and what question does each answer?

`get_customer` ("who is this person, what plan?"), `get_subscription` ("seats, price, active?"), `get_ticket_history` ("what happened before?"), `search_docs` ("what does the help centre say?" — the Phase 5 retrieval pipeline), `check_service_status` ("is anything broken on our side?" — maps open incidents to operational/degraded/outage). Together they are the first two minutes of any good human agent's investigation.

### Q15. Why is `search_docs` a thin wrapper?

Because the retrieval pipeline already exists and is tested (Phase 5). The tool calls `knowledge_service.search_knowledge` in-process and returns its `{results, mode, took_ms}`. One implementation, two consumers (HTTP API and tool) — no drift, no duplicated retrieval logic.

### Q16. How do the read tools handle database sessions?

Each call opens a short-lived `Session(get_sync_engine())` and closes it — the same pattern as the API layer. No session outlives a call, so nothing leaks between workflow steps, and the connection pool is shared with HTTP traffic (no new infra).

### Q17. Do tools raise or return errors?

Tools **raise**; the registry converts. A missing customer raises a clear error inside the tool; the registry's total-error contract turns it into `ok=False`. This keeps each tool trivially simple and concentrates error handling in exactly one place.

---

## Section 5 — Write tools (`backend/app/tools/write_tools.py`)

### Q18. Describe the four write tools and their approval status.

`update_ticket` (status + summary; no approval; refuses while the ticket is `waiting_on_approval`), `create_escalation` (records the named team and sets ticket status escalated; no approval), `reset_demo_setting` (zeroes workspace demo settings; **approval required**), `create_refund_request` (writes a pending refund proposal; **approval required**).

### Q19. What exactly does `create_refund_request` do?

It inserts one `resolution_actions` row with `action_type="create_refund_request"`, `requires_approval=True`, `status="pending_approval"`. It never contacts a billing system and never moves money. When a human approves (Phase 11), the refund executes through the *same registry* with `approved=True`. The money path is: propose → row → human → execute.

### Q20. How do you prove the refund tool can't run unapproved?

Two layers. The registry refuses the call before the tool function ever runs when `approved` is false and the policy requires approval. And there is a test that calls it anyway through the unapproved path and asserts **zero rows** in `resolution_actions` — the negative half of the guarantee: not just "refused," but "nothing was written."

### Q21. Why does `update_ticket` refuse tickets in `waiting_on_approval`?

While a ticket is paused for a human decision, the approval flow owns its state. If a tool could flip the status at that moment, the workflow's checkpoint and the human's pending decision could disagree. The refusal keeps one owner per state transition.

---

## Section 6 — Mock integrations (`integrations/`)

### Q22. Why mocks instead of real SDKs?

The project spec's first non-goal: no real emails, no real refunds. Mocks deliver that honestly — no SDK imports exist to remove later, no API keys exist to leak, and the demo runs fully offline (F14) on a laptop or in CI with zero configuration.

### Q23. Why `typing.Protocol` instead of an ABC base class?

A Protocol is a **structural** contract: the mock satisfies it by having the right method shapes, with no base class and no import from the mock module. A real SDK wrapper would satisfy it the same way. `@runtime_checkable` additionally lets tests assert `isinstance(mock, EmailService)` today.

### Q24. What do the four mocks actually do?

They implement `EmailService`, `ChatService`, `BillingService`, `WorkspaceAdminService` in memory: each call is **recorded** (e.g. `sent` lists) and answered immediately with a plausible result. Nothing leaves the process. The recorded lists are the test oracle — "the reply was delivered" becomes an assertion on a list, no server needed.

### Q25. What happens when you replace a mock with a real service?

Only `factory.py` changes: `get_billing_service()` returns the real adapter instead of the mock. Callers, tools and workflow code depend on the Protocol shape, so the swap is one function body per service. This is dependency inversion priced in advance — the upgrade path is a file, not a refactor.

### Q26. Isn't a mock dangerous — doesn't it hide integration bugs?

It hides *network* bugs while the product is deliberately offline — which is the point. The risk with mocks is callers depending on mock-specific behaviour; that's prevented by coding against the Protocol only, never importing the mock module from production code. When a real adapter lands (Phase 14+), its own tests cover the network side.

---

## Section 7 — Testing and quality

### Q27. How many tests does Phase 6 add and what do they cover?

37 new tests (suite went from 481 to 518, all passing, fully offline). Coverage: policy verdicts for every tool class (reads, bookkeeping, escalation, approval-gated, unknown), registry behaviour (unknown refusal, approval refusal, success path, timeout via a monkeypatched setting, exception conversion), the five read tools against a seeded SQLite database, the write tools' side effects — including the unapproved-refund-writes-nothing test — and the integrations (factory returns Protocol-conformant instances; mocks record calls; confirm flows work).

### Q28. How do you test the timeout without actually waiting 30 seconds?

The test monkeypatches `get_settings` to return a tiny timeout and registers a tool that sleeps longer. `asyncio.wait_for` then fires almost immediately, and the test asserts the `ok=False` result carries the "timed out" reason. Deterministic, no sleeping.

### Q29. How do the tool tests avoid touching a real database?

Each test builds a fresh SQLite engine under `tmp_path`, creates the schema, seeds the few rows it needs, and monkeypatches `get_sync_engine` before reloading the tool modules so they bind the patched engine. `reset_tool_registry()` guarantees no shared state.

### Q30. What lint and style gates does the phase pass?

`ruff check` over `backend/app/tools/`, the new tests and `integrations/` — clean. All new public functions are type-hinted, modules use `from __future__ import annotations`, no bare `except:`, and the whole suite runs offline in ~85 s.

---

## Section 8 — Design trade-offs (the hard questions)

### Q31. Why enforce safety in the registry instead of the LLM's prompt?

Prompts are advisory — a cleverly worded ticket (the injection test CD-1013 proves this) can talk a model around its instructions. Code is not negotiable. The registry gate runs regardless of what the model *believes* it is allowed to do. Prompt guidance shapes behaviour; the registry guarantees it.

### Q32. Could an approved tool still do something wrong?

Yes — approval removes the *gate*, not the risk, which is why approval is recorded as data (who, when, which action) and the executed action still goes through the same registry, timeouts and error contract. The design assumes humans make mistakes too; the audit trail is the backstop.

### Q33. Why is `TOOL_TIMEOUT_SECONDS` a setting and not a constant?

Because the right value depends on the environment: local SQLite is fast, a cloud DB across regions is not, and a future external adapter will be slower still. A setting lets ops tune without a redeploy of logic, and the default (30 s) is safe everywhere.

### Q34. What would you do differently with more time?

Three things: expose a tool-introspection API earlier (the policy table is already UI-ready), add per-tool retry policy (idempotent reads could retry once; writes must not), and move tool execution to a worker queue if workflow volume grows — though the current in-process design is deliberately the simplest thing that satisfies F9.

### Q35. How does Phase 6 connect to what comes next?

Phase 9-10 agents will *request* tools through this registry; Phase 11 wires the approval interrupt — the pending `resolution_actions` rows and the paused LangGraph checkpoint are the two halves that meet when a human clicks Approve. The contract Phase 6 built (named tools, policy verdicts, pending rows, Protocol-shaped services) is exactly what those phases consume without modification.