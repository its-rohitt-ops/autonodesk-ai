# Phase 7 — Infrastructure Design Evolution

*How the Phase 7 guardrails are wired, routed, and would eventually sit in the deployed stack — component by component, with mermaid diagrams, from "pure functions in the backend process" to the production topology.*

> Phase 7's infrastructure story, like Phase 6's: the guards add **no new process, no new
> port, and no new dependency**. They are pure functions inside the existing backend process.
> The interesting infrastructure questions here are about *call-site wiring* (where in the
> request lifecycle each guard runs) and about what happens when the same code runs on a
> laptop, in a container, and in the cloud.

---

## Starting point — infrastructure after Phase 6

```mermaid
graph TB
    subgraph Host["Developer machine / single container"]
        BE["FastAPI :8000<br/>backend/app · agents/rules.py · tools/"]
        DB[(SQLite ./data/support.db<br/>or Postgres)]
        RD[(fakeredis in-process<br/>or Redis :6379)]
        VS[(vector store<br/>in-memory)]
    end
    FE[Next.js :3000] -->|HTTP| BE
    BE --> DB
    BE --> RD
    BE --> VS
    subgraph NotYet["Not built"]
        G[Guardrails module]
        MEM[Memory layer]
    end
    style G stroke-dasharray: 5 5
    style MEM stroke-dasharray: 5 5
```

Ports in play are unchanged: **:3000** frontend, **:8000** backend, **:6379** Redis, **:6333**
Qdrant (cloud only). Phase 7 adds **zero new ports** — in demo mode and cloud mode alike.

---

## P7-1 — Rules: import-time wiring inside the backend process

`agents/rules.py` is a module of pure functions and one frozen table. Its "infrastructure" is
import wiring only:

```mermaid
graph LR
    subgraph Proc["One Python process (the backend)"]
        FUTURE["Phase 9/10 callers<br/>(Supervisor node, graph)"] -->|"import"| R["agents/rules.py<br/>rule_category · rule_severity<br/>ESCALATION_RULES"]
        R -->|returns| F["frozen dataclasses<br/>PolicyEscalationDecision"]
    end
    style R fill:#e8f5e9
```

| Concern | P7-1 answer |
|---|---|
| Lifecycle | Module-level constants; no singleton, no state, nothing to reset |
| I/O | None — no DB, no network, no env reads. Deterministic by construction |
| Config surface | None. The rule tables are code, not configuration |
| Test wiring | Unit tests import the module directly; no app, no fixtures, no mocking |

Infrastructure consequence: the rules are identical on a laptop and in a container because
they are a property of the code, not of the topology. There is nothing to health-check.

---

## P7-2 — Guardrails module: one module, three guards, call-site routing

The injection scanner and the prompt helpers are also in-process. The wiring question is
*where in the request lifecycle* each piece runs:

```mermaid
graph TB
    subgraph BE["FastAPI :8000"]
        API["api/tickets.py<br/>POST /tickets/{id}/run"]
        subgraph Guard["backend/app/core/guardrails.py + agents/prompts.py"]
            SCAN["scan_for_injection(text)"]
            WRAP["wrap_untrusted(text, label)"]
            PRE["SECURITY_PREAMBLE"]
        end
        FUTURE2["Phase 9/10: prompt assembly<br/>and workflow nodes"]
    end
    API -->|"run workflow"| FUTURE2
    FUTURE2 -->|"scan ticket text"| SCAN
    FUTURE2 -->|"wrap as data"| WRAP
    FUTURE2 -->|"preamble on top"| PRE
    SCAN -->|"flagged? patterns"| EVT["workflow_events<br/>(audit, advisory only)"]
    style Guard fill:#e8f5e9
```

Wiring details:

| Concern | P7-2 answer |
|---|---|
| Where the scan runs | At ticket-understanding time (Phase 9/10 node), before any prompt is assembled |
| Where the wrap runs | Prompt assembly: preamble first, then the wrapped untrusted block with its random boundary |
| Randomness | `secrets`-grade random boundary per wrap call — never persisted, never reused |
| Enforcement | None in this module. The flag is advisory; the registry gate (P6-1) and approval (P11) enforce |
| Config surface | None. Patterns are code constants |

The random boundary is the only non-deterministic element in Phase 7, and it is
infrastructure-relevant in one way: it must not be cached or shared across requests, so it is
generated per call and never stored.

---

## P7-3 — Output validation: the send-time gate on the existing request path

Output validation sits on the path a drafted reply already takes — draft → validate → show /
send. No new component, just a mandatory check between two existing steps:

```mermaid
graph LR
    subgraph BE["FastAPI :8000 (unchanged topology)"]
        DRAFT["Phase 9/10: ResolutionAgent<br/>drafts reply"] --> V["validate_customer_output(reply,<br/>allowed_customers, forbidden_customers)"]
        V -->|"ok"| SHOW["shown to agent ·<br/>POST /tickets/{id}/reply"]
        V -->|"risk=high"| ESC["blocked → escalate /<br/>human review (Phase 11)"]
    end
    style V fill:#e8f5e9
```

| Concern | P7-3 answer |
|---|---|
| Call sites | Draft time (first gate, Phase 10) and send time (re-check, Phase 11) — same function both times |
| Input contract | The caller supplies the ticket owner's identifiers as `allowed_customers`; other customers' known identifiers as `forbidden_customers` |
| Result plumbing | `risk="high"` travels inside the `OutputValidation` result, so the graph node raises the run's risk directly — no side channel |
| Config surface | None. Placeholder and host lists are code constants |

Why no new infrastructure: the validator is pure, so it runs identically wherever the reply
is drafted. The only wiring requirement is that **both** call sites pass the same customer
identifiers — a contract the API contract docs will pin in Phase 11.

---

## P7-4 — Secret scrub: a mandatory hop before every persist

The scrubber's wiring is the simplest of the four: every string that is about to be written
to durable storage passes through it first.

```mermaid
graph TB
    subgraph BE["FastAPI :8000"]
        NOTE["Phase 8: memory notes<br/>Phase 10: workflow events"] --> S["scrub(text)"]
        S -->|"cleaned text +<br/>removed category names"| DB[(SQLite / Postgres<br/>customer_memory · workflow_events)]
    end
    style S fill:#e8f5e9
```

| Concern | P7-4 answer |
|---|---|
| Call sites | Phase 8 memory writes, Phase 10 event writes — one function, two consumers |
| What is stored | Cleaned text only; the secret never reaches the database, not even encrypted |
| Audit trail | `removed` carries category names only ("card_number"), so the log can record that a note had secrets without storing them |
| Idempotence | Re-scrubbing already-scrubbed text is a no-op, so double-wiring the same string is safe |
| Config surface | One optional parameter (`marker`), default `[REDACTED]` |

The ordering guarantee (specific credential shapes before the generic card pattern) is a
property of the function itself — callers cannot get it wrong by accident.

---

## End state — where Phase 7 lives in the deployed stack

```mermaid
graph TB
    subgraph Cloud["Production topology (Phase 14)"]
        subgraph Web["Frontend container"]
            FE[Next.js :3000]
        end
        subgraph Api["Backend container"]
            FAST[FastAPI :8000]
            G2["guardrails.py<br/>(scan · validate · scrub)"]
            R2["agents/rules.py"]
            P2["agents/prompts.py"]
            FAST --- G2
            FAST --- R2
            FAST --- P2
        end
        PG[(Postgres / Supabase)]
        RD[(Redis)]
        QD[(Qdrant)]
        LLM[LLM provider]
    end
    FE -->|HTTPS · JWT| FAST
    FAST --> PG
    FAST --> RD
    FAST --> QD
    FAST --> LLM
    style G2 fill:#e8f5e9
    style R2 fill:#e8f5e9
```

The guards ship **inside the backend container** — no sidecar, no separate service, no extra
port. That is deliberate:

1. **One deployable unit.** The safety guarantees travel with the code; there is no separate
   guard service to version, scale, or desynchronise.
2. **Same behaviour everywhere.** Demo mode (SQLite, fakeredis, fake LLM) and cloud mode
   (Postgres, Redis, real provider) run identical guard code — the guards touch neither.
3. **Testable without the stack.** All 76 Phase 7 tests (35 rules + 18 injection + 20 output
   + 21 scrub, minus overlaps across files) run offline in the unit-test tier; none needs a
   database, a network, or an LLM.

What Phase 7 leaves for later infrastructure phases: nothing to configure, nothing to
monitor beyond the existing audit log (`workflow_events` already records guard verdicts), and
no deployment surface. The guards are code, and code is the most reliable place to put them.