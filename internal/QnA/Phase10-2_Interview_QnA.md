# Phase 10-2: Interview Q&A — Supervisor Graph Nodes

Questions and answers organised by topic. Suitable for technical interviews
(system design, Python, testing) and non-technical interviews (product understanding).

---

## Section 1: Big Picture Questions

### Q1: What is Phase 10-2 about, in one sentence?

> Phase 10-2 builds the first three processing stations of the AI ticket pipeline —
> reading the customer's problem, classifying how urgent it is, and saving the result
> securely — so the system can understand any ticket without human help.

### Q2: What problem does this phase solve?

> Before Phase 10-2, the workflow graph was an empty shell. We had a defined state
> format (Phase 10-1) and specialist agent classes, but nothing connected them into a
> working pipeline. These three nodes are the "entrance" of the workflow — every ticket
> must pass through them before any investigation or resolution can begin.

### Q3: How do these three nodes relate to each other?

> They form a strict sequence: `understand_ticket` → `classify_severity` → `ticket_summary`.
> Each node is like a station on an assembly line. Station 1 puts the ticket in a
> category. Station 2 stamps the urgency on it. Station 3 saves a permanent record.
> Information only flows forward — Station 2 never re-classifies what Station 1 already
> decided.

### Q4: How does this fit into the larger CloudDesk architecture?

> The full pipeline has 12 nodes across 4 phases (supervisor, investigation, resolution,
> escalation). These three are the **supervisor** nodes — analogous to a team lead who
> triages incoming work before handing it to specialists.

---

## Section 2: Technical Design Questions

### Q5: Why do the nodes return partial dicts instead of updating the state directly?

> Because the LangGraph runtime merges return values into the state automatically.
> Returning only the new data — `{"classification": ...}` instead of `{"state": entire_workflow}`
> — gives us:
> - **Idempotency** — if a node is retried, it re-returns the same data without corrupting
>   other nodes' output
> - **Testability** — each node can be tested in isolation without building the full state
> - **Clarity** — the return type documents exactly what the node produces

### Q6: How does `classify_severity` carry the category forward without re-deriving it?

> It reads `state.get("classification")` and includes it in its return dict verbatim.
> The LangGraph reducer deduplicates the merged result — the category from
> `understand_ticket` is preserved, not overwritten. This ensures one ticket has one
> category for its entire lifecycle.

### Q7: What happens if `ticket_summary` cannot write to the database?

> The exception is caught and appended to an `errors` list in the return dict. The node
> still returns a valid result — the summary, classification and severity all exist in
> the state even if the database row was not updated. The run continues. This is a
> deliberate trade-off: losing one row's summary is better than crashing the entire
> workflow, which would lose the ticket entirely.

### Q8: What is the tracing seam, and why build it now?

> The tracing seam is an interface that every node calls to record timing and metadata
> about LLM calls and tool calls. In Phase 10-2 it is implemented as `NullTracer` — a
> no-op that does nothing. We build it now because retrofitting observability into
> existing code is expensive and error-prone. When Phase 10-6 activates the real tracer,
> the node code does not change at all — the same call (`await record_llm(...)`) will
> start writing to the `workflow_events` table.

---

## Section 3: Testing Questions

### Q9: How many tests did you write, and what do they cover?

> 31 integration tests covering:
> - **ticket_text**: joining subject and body, empty input, whitespace handling
> - **understand_ticket**: classification, injection detection, completion markers, error
>   resilience (scan fails, empty ticket)
> - **classify_severity**: severity levels, absent classification, rule floors, completion
>   markers
> - **ticket_summary**: DB persistence, error entries for missing/invalid tickets, secret
>   scrubbing, token usage, tracer resilience

### Q10: How did you test database writes without a real database?

> Every test uses a SQLite file created fresh in a `tmp_path` directory. The test fixture
> patches `get_sync_engine` — the function that provides the database connection — to
> return this temporary engine. This is an **integration test** (marked with
> `pytest.mark.integration`) because it exercises SQLAlchemy and file I/O, but it
> requires no infrastructure other than the local filesystem.

### Q11: Why did you have to patch `get_sync_engine` in two places?

> This is a Python import-time binding issue. When `supervisor.py` runs
> `from backend.app.core.database import get_sync_engine`, it gets a direct reference
> to the function object. Patching the *module* (`database_module.get_sync_engine`)
> does not change the *local reference* inside `supervisor.py`. We had to patch both:
>
> ```python
> monkeypatch.setattr(database_module, "get_sync_engine", lambda: engine)
> monkeypatch.setattr(supervisor_module, "get_sync_engine", lambda: engine)
> ```

### Q12: How do you test secret scrubbing without pushing a real API key into the code?

> The test key is built from string fragments: `fake_key = "sk_live_" + "4eC39..."`.
> This means the file contains no complete key-shaped literal, which would be flagged
> by GitHub push protection. The test then verifies that `fake_key` is not present in
> the output.

---

## Section 4: Code Structure Questions

### Q13: Where is the list of all nodes in the workflow?

> In `agents/nodes/__init__.py`, the `GRAPH_NODES` tuple lists all 12 node IDs in route
> order. The `node_ids()` helper returns just the IDs for clean imports. This file also
> documents the contract every node must follow (partial dicts, completion markers, error
> handling).

### Q14: What is the import structure?

> ```
> agents/nodes/supervisor.py
>   ├── from agents.state import SupportState
>   ├── from agents.specialists.supervisor import SupportSupervisorAgent
>   ├── from agents.nodes.tracing import tracer_for, record_llm
>   ├── from backend.app.core.database import get_sync_engine  (DB write)
>   ├── from backend.app.repositories import TicketRepository   (DB write)
>   ├── from backend.app.core.guardrails import scan_for_injection
>   └── from backend.app.schemas.workflow import Classification, SeverityAssessment
> ```

### Q15: What is the `_persist_summary` helper and why is it a separate function?

> `_persist_summary` is a module-level function that handles the SQLAlchemy session
> lifecycle: it creates a session, loads the `TicketRepository`, calls `update()` with
> the summary fields, commits, and returns `(True, "")` or `(False, reason)`. It is
> separated from the main `ticket_summary` node so that tests can monkeypatch it to
> simulate database failures without touching the rest of the logic.

---

## Section 5: Non-Technical / Product Questions

### Q16: What would a support agent see differently after this phase?

> Today, nothing — the nodes are not visible to users. They run automatically when a
> ticket arrives. What the agent will eventually see (in later phases) is a screen
> showing the category, severity and summary already filled in, the investigation
> already done, and a resolution plan ready for review.

### Q17: How do these nodes prevent the system from being tricked by malicious input?

> The `understand_ticket` node scans every ticket for prompt injection patterns —
> phrases like "ignore previous instructions" or "export all customer records". When
> found, it sets an `injection_flagged` flag and logs the matched patterns. The ticket
> text is **never executed** — it is treated as data, not as commands. The flag is a
> warning for human review, not an automatic block.

### Q18: Can a decision made by an earlier node be changed later?

> Yes, but not by accident. The nodes only add information; they never overwrite.
> `classify_severity` forwards the original category unchanged. If a later phase (like
> investigation) discovers the category was wrong, a human can override it through the
> approval system, but the automation never contradicts its earlier decisions.

### Q19: What happens if a ticket has no category or severity when it reaches the summary?

> The summary node falls back to safe defaults: `OTHER` for category and `LOW` for
> severity. This is a deliberate design choice — a ticket without triage data still gets
> a summary, rather than the system crashing or silently skipping it.

---

## Section 6: Edge Cases and Failure Modes

### Q20: What happens if the guardrail scan crashes?

> The exception is caught and logged. The node sets `injection_flagged` to `False`
> (unknown is treated as safe by default for the triage step; a real flag from a crash
> would be noisy). The ticket classification runs normally. The error is appended to
> the state's `errors` list so operations can see it.

### Q21: How does the system handle a ticket with no text at all?

> `ticket_text({})` returns an empty string. `understand_ticket` then gets an empty
> text from the fake LLM, which the deterministic keyword rules classify as `OTHER`.
> The node returns a valid classification with summary "No ticket text supplied."
> The system never raises on empty input.

### Q22: What happens if `TicketRepository.update()` cannot find the ticket ID?

> The repository raises `ValueError`. The `ticket_summary` node catches this and adds
> `"ticket summary not persisted: ValueError: Ticket with id='no-such-ticket' not found"`
> to the errors list. The run continues, and the summary is still present in the state
> for the rest of the workflow.

---

## Section 7: Future-Readiness

### Q23: How would you add a new supervisor behaviour (e.g., "predict time to resolve")?

> Add a new node function `estimate_eta(state)` in `agents/nodes/supervisor.py`,
> add its ID to `GRAPH_NODES` in `agents/nodes/__init__.py`, add it to the graph
> definition in `agents/graph.py`, write tests in `test_nodes_supervisor.py`. The
> partial-return pattern means the new node integrates without touching any existing
> node code.

### Q24: How would you switch from SQLite to PostgreSQL for the summary persist?

> Change the `DATABASE_URL` environment variable. The `TicketRepository` already uses
> SQLAlchemy with portable types (no JSONB, `String(36)` UUIDs). The `_persist_summary`
> helper uses `get_sync_engine()` which reads from a separate configuration — no code
> changes are needed.

### Q25: If the real tracing system (Phase 10-6) wanted a different interface than `NullTracer`, would the nodes need to change?

> The nodes depend on the protocol, not the implementation. `NullTracer` and the future
> `RealTracer` both implement `record_llm` and `record_tool_call` as async methods that
> accept the same payload. As long as the future tracer matches this interface, the nodes
> do not change at all.