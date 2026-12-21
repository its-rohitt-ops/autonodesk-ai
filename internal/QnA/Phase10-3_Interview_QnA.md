# Phase 10-3: Interview Q&A — Investigate Graph Nodes

Questions and answers organised by topic. Suitable for technical interviews
(system design, Python, testing) and non-technical interviews (product understanding).

---

## Section 1: Big Picture Questions

### Q1: What is Phase 10-3 about, in one sentence?

> Phase 10-3 builds the three "investigation" stations of the AI ticket pipeline —
> learning who the customer is, gathering evidence from the knowledge base and past
> tickets, and diagnosing probable causes — so a human agent receives a fully
> researched ticket instead of an empty one.

### Q2: What problem does this phase solve?

> After Phase 10-2, the system knows a ticket exists, what category it belongs to,
> and how urgent it is — but it knows nothing about the *content* of the problem.
> Phase 10-3 is the detective stage: it assembles the customer profile, cites
> knowledge-base evidence, finds similar resolved cases, and produces a numbered
> troubleshooting plan. Without it, the resolution and escalation nodes would have
> nothing to act on.

### Q3: How do these three nodes relate to each other?

> They form a strict pipeline: `customer_context` → `knowledge_retrieval` →
> `troubleshooting`. Each node reads what the earlier nodes committed to the state
> and adds its own slice — the customer context informs the diagnosis, the
> retrieved evidence informs the diagnosis, and each node never overwrites or
> re-derives what came before it. A missing input degrades a section; it never
> stops the run.

### Q4: How does this fit into the larger CloudDesk architecture?

> The full workflow has 12 nodes across four stages (supervisor, investigate,
> resolve, escalate). These three are the **investigate** stage. Each node is a thin
> wrapper around a specialist agent class built in Phase 9 (`CustomerAgent`,
> `KnowledgeAgent`, `TroubleshootingAgent` in `agents/specialists/`) — the node
> handles the LangGraph contract (state in, partial dict out, tracing, completion
> markers), the specialist handles the domain logic.

### Q5: Why is the investigation stage important to a support business?

> Research is the most time-consuming part of a support shift. An agent today must
> look up the customer's account, search the knowledge base, scan past tickets,
> and think about causes — often 10-20 minutes before typing a first reply. This
> stage does that research automatically and hands a human a ticket that already
> says: here is who they are, here is the evidence, here are the likely causes and
> the steps to fix it.

---

## Section 2: Technical Design Questions

### Q6: Why do the nodes return partial dicts instead of the full state?

> Same contract as the supervisor nodes: LangGraph merges the return value into the
> state. Each node returns only its own typed slice — `{"customer_context": ...,
> "knowledge": ..., "diagnosis": ...}` — plus the two reducer keys every node
> claims (`completed_nodes`, `current_node`). This keeps nodes idempotent, testable
> in isolation, and prevents one node from accidentally clobbering another's output.

### Q7: Why are the payloads stored as typed slices and never as reducer fields?

> `knowledge_retrieval` produces the largest output in the workflow — the retrieved
> KB articles. A reducer field is copied into the checkpoint after *every*
> subsequent node, so putting retrieved documents there would re-write the same
> articles to the checkpointer repeatedly. A replaced-in-place typed slice is
> written once. This is a deliberate storage decision documented in the node
> module (CLAUDE.md §7.3).

### Q8: How does the pipeline read prior nodes' work without re-deriving it?

> `knowledge_retrieval` reads `state.get("classification")` — the F2 answer the
> supervisor stage committed — and uses its category to steer retrieval; if the
> classification is absent it passes `None` and lets the deterministic keyword
> path handle it, but never invents a new category. `troubleshooting` reads
> `classification`, `customer_context` and `knowledge` from state, falling back to
> `Category.OTHER` only when no classification exists at all. The F2 decision is
> read, never contradicted.

### Q9: Where is the LLM called in this stage, and where is it deliberately not?

> Only `troubleshooting` may call a model — one guarded call to generate probable
> causes and steps, with a deterministic playbook as the fallback. `customer_context`
> is pure database facts, and `knowledge_retrieval` is fully deterministic (hybrid
> retrieval plus Jaccard token overlap — no model scoring). That keeps two of three
> nodes free of model cost, model latency, and model risk.

### Q10: What is the `_usage_of` helper and why does it not look like a simple attribute read?

> It reads usage counters defensively: `getattr(model, "token_usage", None)` and
> returns the raw dict only if it actually is one, otherwise `{}`. The Phase 9
> specialists in this stage expose no `token_usage` attribute at all, so offline
> runs report zero usage and the cost metrics stay honest rather than guessing at
> a price. The helper also guards against a future specialist that returns a
> non-dict usage shape.

---

## Section 3: Error Handling and Resilience Questions

### Q11: What happens when the customer cannot be found?

> The `CustomerAgent` answers honestly: a `CustomerContext` with `found=False` and
> empty sections. The node stores that degraded context as-is — it is *not* an
> error entry and *not* a crash — and the route continues. The ticket is still
> classified, still investigated, still resolved; the human agent simply sees "no
> matching customer record" instead of a profile.

### Q12: What happens when the knowledge base is empty, or the search tool is refused?

> Both degrade to empty evidence, not failure. If the `search_docs` tool is refused
> by the tool registry's approval gate, the retrieval path returns no evidence and
> records that the search was refused; an empty index simply returns no chunks. The
> `KnowledgeFindings` slice is stored with whatever it has (possibly empty lists),
> and `troubleshooting` runs on the playbook alone.

### Q13: What happens if the LLM fails during troubleshooting?

> The specialist's guarded model call catches the failure and returns a
> deterministic fallback: playbook steps for the ticket's category plus generic
> probable causes. The node never sees the exception — the `Diagnosis` it receives
> is always valid. This is why the node module says "the node mostly can't fail
> except unexpected exceptions": degradation lives inside the specialists as data,
> not in try/except blocks scattered across nodes.

### Q14: Can these nodes fail at all?

> Practically, only through unexpected exceptions — a bug, an out-of-memory
> condition, or a state that violates its own type contract. Every *expected*
> failure mode (unknown customer, empty KB, refused tool, model outage, missing
> classification, blank ticket text) has a defined degraded answer that flows
> through the state. The design principle: **degradation is data, not a crash**.

### Q15: What happens if a ticket arrives with no subject or body at all?

> The `_subject` and `_body` helpers return `""` — they check `isinstance(value,
> str)` and strip, so a missing key never raises. A blank ticket text retrieves no
> KB evidence and the playbook still yields a next step, so the workflow completes
> and the resolution stage gets *something* to work with rather than nothing.

---

## Section 4: Data and Integration Questions

### Q16: How does the customer node reach the database and other tools?

> Through the shared **tool registry** (`backend/app/tools/`). The `CustomerAgent`
> calls named tools — `get_customer`, `get_subscription`, `get_ticket_history` —
> plus the long-term memory facade for notes, and a tool for open incident titles.
> Every field in the context is a database fact, not a judgement. The registry also
> enforces policy: a tool that requires approval and is not approved returns a
> refusal the specialist handles as a degraded section.

### Q17: What is in the `CustomerContext` slice?

> A typed `CustomerContext` model: the customer facts, subscription facts (billing
> and quota, `None` when the customer has no subscription), active workspace names,
> previous tickets, memory notes, open incident titles, and the `found` flag. Each
> section loads independently — a failing subscription lookup leaves the rest of
> the context intact.

### Q18: How does `knowledge_retrieval` find evidence and similar cases?

> Two deterministic paths. For KB evidence it runs hybrid retrieval (semantic plus
> keyword) through the `search_docs` tool, returning typed chunk rows with chunk-ID
> citations so every claim is traceable to its source article. For similar resolved
> cases it computes Jaccard token overlap — |A ∩ B| / |A ∪ B| — between the ticket
> tokens and the corpus in `sample_data/previous_resolutions.json`, keeping only
> cases above a similarity floor so "similar" cases are evidence, not noise.

### Q19: Why is the similar-case matching Jaccard and not an embedding model?

> Because it must be deterministic, free, and explainable. Jaccard overlap on
> token sets is reproducible (same input, same score, always), costs nothing per
> ticket, and can be audited by anyone — you can see exactly which tokens matched.
> A model-scored similarity would add cost, latency, and a non-reproducible score
> for marginal benefit at this corpus size.

### Q20: How does the tracing seam work in these nodes?

> Same pattern as Phase 10-2: each node calls `tracer_for(state)` and
> `record_llm(...)` with the node name, usage counters and elapsed milliseconds.
> Today the tracer is the no-op implementation, but the calls are already in place
> — when Phase 10-6 activates the real tracer, these nodes do not change. Tests
> verify no `workflow_events` rows are written in DEMO mode.

---

## Section 5: Testing and Quality Questions

### Q21: How many tests did you write, and what do they cover?

> 26 integration tests in `backend/tests/workflow/test_nodes_investigate.py`:
> - **customer_context**: partial-dict shape, completion markers, unknown customer
>   degraded (not crashed), missing customer id, every section routed via the
>   registry stub, zero LLM usage, no workflow events
> - **knowledge_retrieval**: partial-dict shape, cited evidence from an indexed KB,
>   typed evidence from a stubbed search, refused tool degrades to no evidence,
>   blank text retrieves nothing, missing classification does not re-derive one,
>   similar cases from the resolved corpus, zero usage
> - **troubleshooting**: partial-dict shape, F2 category selects the playbook,
>   missing classification falls back to `OTHER`, blank ticket still yields steps,
>   reads the context and knowledge slices, zero usage offline, no workflow events
> - **pipeline**: the stage runs in order and only adds its own slices; a degraded
>   customer still routes the ticket

### Q22: How do the tests stay offline?

> By construction, in two layers. The app runs with `LLM_PROVIDER=fake` in DEMO
> mode, so no real provider is contacted; and an autouse `offline_guard` fixture
> in `backend/tests/conftest.py` fails any test that opens a network socket. The
> DB-backed paths (customer lookup, memory recall) run on a file-backed SQLite
> engine under `tmp_path`; everything else is deterministic code the assertions
> re-derive.

### Q23: How did you drive the specialists down specific paths without a real database behind every tool?

> A `stub_registry` fixture: a `ToolRegistry` subclass whose `execute` returns a
> canned `ToolResult` per tool name. The tests inject it into the specialist so a
> "found customer" or an "evidence row" comes from a fixture dict rather than from
> SQL. A separate `clean_registry` fixture resets the shared registry before and
> after each test so the real tools never touch the real DB.

### Q24: What does the pipeline test actually assert?

> Two things. First, that running the three nodes in order produces the union of
> their slices and *only* their slices — no node writes a reducer field, and no
> node touches another node's output. Second, that a fully degraded run (unknown
> customer) still completes all three nodes and still produces a diagnosis,
> proving the route never loses a ticket because research came up empty.

### Q25: Why is the whole file marked `pytest.mark.integration`?

> Because even the "isolated" node tests exercise real seams — SQLAlchemy engines,
> the shared tool registry, the specialist classes, the tracing seam. That makes
> them integration tests by definition, even though they run in seconds with no
> infrastructure beyond the local filesystem.

---

## Section 6: Scalability and Performance Questions

### Q26: What would need to change for production-scale knowledge retrieval?

> Three things. The hybrid search would move from the demo tool path to a real
> vector index (e.g. pgvector) with an embedding model — the retrieval *interface*
> (`search_docs` via the registry) does not change, so the node code stays put.
> The Jaccard similar-case search is O(corpus) per ticket and would be replaced by
> an ANN query over stored ticket embeddings at large volumes. And retrieved
> evidence would be paginated or summarised before it reaches the diagnosis prompt,
> so the LLM context stays within budget.

### Q27: What is the cost profile of this stage per ticket?

> Two of three nodes cost nothing at inference: `customer_context` is database
> reads, `knowledge_retrieval` is retrieval plus a set-overlap computation. Only
> `troubleshooting` may make one LLM call, and even that is guarded with a free
> deterministic fallback, so a model outage degrades quality, not availability.
> The `token_usage` counters are already wired so real per-ticket cost is visible
> the moment a paid provider is enabled.

### Q28: Could the three nodes run in parallel?

> Not as designed, and that is deliberate. `knowledge_retrieval` needs the
> classification (which depends on ticket text from the supervisor stage) and
> `troubleshooting` needs both earlier slices — it is a true data dependency chain.
> The one parallelism worth considering at scale is loading the customer context
> concurrently with retrieval, since they read disjoint state; but the pipeline's
> latency is dominated by the single diagnosis call, so the gain would be small.

### Q29: What happens at scale to the checkpoint storage?

> This is exactly why the payloads are typed slices rather than reducer fields:
> retrieved KB articles and diagnosis text are written once to the checkpointer,
> not copied into every subsequent checkpoint. At production scale you would also
> move the checkpointer from the file-backed `./data/checkpoints.db` to a
> database-backed or cache-backed implementation — the node contract does not
> change, because the nodes never touch the checkpointer directly.

---

## Section 7: Security and Guardrails Questions

### Q30: What stops a malicious ticket body from hijacking the diagnosis LLM?

> Several layers. Ticket text is treated as data, not instructions, everywhere it
> flows: the supervisor stage already scanned it for injection patterns and set an
> `injection_flagged` flag in Phase 10-2. The `TroubleshootingAgent`'s guarded
> model call wraps the prompt with a security preamble that instructs the model to
> treat ticket content as untrusted input, and the output is validated into a typed
> `Diagnosis` schema — free-form model text cannot smuggle extra fields into the
> state.

### Q31: Why does `troubleshooting` never re-classify the ticket?

> Because re-derivation is a security and consistency hazard: if a later node
> could invent a different category, a malicious or confused input could steer the
> playbook toward the attacker's preferred outcome, and the run would contradict
> itself. The node reads the committed F2 category verbatim; only when it is
> genuinely absent does it fall back to the neutral `Category.OTHER`, whose
> playbook still gives a next step but implies no category-specific privilege.

### Q32: How does the tool policy protect the customer node?

> The customer node can only reach data through the tool registry, which enforces
> an approval gate: tools marked as requiring human approval return a refusal
> unless explicitly approved. A refused tool degrades one context section rather
> than exposing data or crashing — the node has no direct database handle of its
> own, so it cannot bypass the policy even by bug.

### Q33: What secrets could this stage touch, and how are they protected?

> None are stored or returned by these nodes: the specialists read profiles,
> subscriptions and KB chunks, and the typed schemas have no field for
> credentials. The test suite reinforces this habit — fake keys in fixtures are
> built by concatenation (`"sk_live_" + "..."` fragments) so no key-shaped literal
> ever lands in the repo, which keeps GitHub push protection clean.

### Q34: What would a human reviewer see if they wanted to audit an investigation?

> A complete, deterministic paper trail. Every KB claim carries a chunk-ID citation
> back to its source article; the similar cases list shows the corpus tickets it
> matched and above the similarity floor; the diagnosis distinguishes model output
> from playbook steps (model first, playbook appended); and once the real tracer
> lands in Phase 10-6, every node records timing and metadata to
> `workflow_events`. The Jaccard matching is fully reproducible, so an auditor can
> re-run the exact computation and get the same score.

---

## Section 8: Future-Readiness

### Q35: How would you add a new investigate behaviour (e.g., "estimate time to resolve from history")?

> Add a new specialist method (or a small new specialist), wrap it in a node
> function in `agents/nodes/investigate.py` following the same read-state → run
> specialist → trace → partial-dict shape, add its ID to `GRAPH_NODES` and the
> graph definition, and add tests to the investigate test file. Because the nodes
> only add their own slices, the new node integrates without touching any existing
> node code.

### Q36: What would it take to switch from the fake LLM to a real provider for diagnosis?

> Almost nothing in this stage: the guarded model call inside `TroubleshootingAgent`
> already selects the provider from configuration, the fallback already handles a
> failed call, and the usage counters are already collected via `_usage_of`. You
> would set the provider environment variable, enable the real tracer for
> observability, and re-run the integration suite — the fake-provider tests remain
> as the offline guarantee.

### Q37: If the KB moved from the demo tool to a real vector store, would the nodes change?

> No. The node depends on the *contract* — `KnowledgeAgent().run(text, subject,
> category)` returning a `KnowledgeFindings` slice — not on how retrieval is
> implemented underneath. Swapping the tool's backend is a data-layer change; the
> pipeline, its degradation rules, and its tests stay as they are.