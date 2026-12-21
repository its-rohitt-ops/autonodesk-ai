# Phase 8 — Interview Q&A: Memory

*Every likely interview question about the Phase 8 components (short-term Redis facade, long-term customer memory, the recall/record service), with answers grounded in what was actually built.*

---

## Section 1 — The big picture

### Q1. What is Phase 8 and why does it exist?

Phase 8 gives the platform memory. Before it, every ticket was a stranger's first ticket: the third call about the same broken login looked identical to the first, the customer repeated themselves, and the same expensive knowledge lookup ran again for every ticket with the same problem. Phase 8 builds two storage tiers — a short-term, self-expiring tier in Redis (P8-1) and a durable per-customer tier in the database (P8-2) — plus one service the workflow calls (P8-3). The governing principle: **remembering must never be able to break a ticket.**

### Q2. Why two tiers instead of one database table?

Because the two kinds of memory have opposite risk profiles. Scratch notes for one ticket are worthless after a day and slightly risky to keep, so they expire automatically in 24 hours (300 seconds for the cache). Customer history is valuable for years and dangerous to get wrong, so it is scrubbed, de-duplicated and hard-scoped per customer. One store would force one policy on both — either you keep scratch notes forever or you throw away the history that took a resolved ticket to produce.

### Q3. What are the requirements Phase 8 satisfies?

**F4** — the agent loads the customer, subscription, workspace, previous tickets and memory notes before investigating. **F11** — every completed run writes a ticket summary and updates customer memory. **N7** — no secrets in memory notes, and no note may contain another customer's data. The spec's exit criteria: the memory facades are the only writers of `customer_memory`, and notes never include another customer's data.

### Q4. Why does memory never fail a ticket?

Memory is an enhancement, not a dependency. If Redis or the database is unreachable, recall returns whatever it can — usually an empty list — and the workflow investigates and replies anyway. That is a *thinner* answer, not a wrong one and not a missing one. `recall_customer` is the only place that decision is made, and it is enforced by tests that hand the facade a session which raises on every call.

### Q5. What does Phase 8 hand to later phases?

| Piece | Consumer |
|---|---|
| `recall_customer` | P10 `customer_context` node (F4) |
| `record_resolution` | P10 `memory_update` node (F11) |
| `ShortTermMemory` retrieval cache | `search_knowledge`, the RAG hot path |
| `build_cache_key` | Cache invalidation, evaluation runs |

---

## Section 2 — Short-term memory (`memory/short_term.py`)

### Q6. What lives in the short-term tier?

Three keys, per ticket: the conversation (`memory:conv:{ticket_id}`, a list of role/content turns), the workflow state (`memory:wf:{ticket_id}`, JSON so a paused run can resume), and the retrieval cache (`rag:{mode}:{category}:{top_k}:{query}`). The first two expire in 24 hours, the cache in 300 seconds.

### Q7. Why do the cache keys have no `memory:` prefix?

Because the shape is fixed by the spec: `rag:{mode}:{category}:{top_k}:{query}` (CLAUDE.md §7.5). Phase 8 implements to that contract rather than inventing a nicer one. A detail that matters: the query is the **last** segment, so colons inside the query text cannot corrupt key parsing. `build_cache_key` also lower-cases the mode and trims the query, so `"API"` and `"api "` hit the same entry.

### Q8. Why per-key TTL instead of a nightly cleanup job?

Three reasons. Expiry is enforced by the store, so there is no sweeper to write, monitor, or forget to deploy. A process restart cannot leave keys behind without a TTL, because the TTL is set on **every write**, not once. And the bound is per key: one customer's stale conversation cannot push out another's fresh one. The cost is one extra `expire` call per write, which is free at this volume.

### Q9. Why `rpush` + `ltrim` + `expire` + `llen` instead of a pipeline?

Because `fakeredis` has no `pipe()`. A facade that cannot run offline is a facade nobody tests, and the offline property is worth more here than the round-trips — this is a support platform, not a high-throughput cache. It also means the demo runs with no Redis at all, which is requirement F14.

### Q10. What happens when a cached value is corrupt?

It is deleted, then read as a miss, and the retrieval runs again. Deleting rather than keeping matters: a corrupt value that stays would be re-read on every request forever, while one deleted value costs a single re-computation. The facade swallows the underlying error, because a broken cache entry is not a reason to fail a ticket.

### Q11. How is the cache actually used, and what does a hit look like?

`search_knowledge` gained a `use_cache: bool = True` parameter. On a hit it returns the stored results with `took_ms == 0.0` — an honest zero, not a faked measurement, so the observability data still tells the truth about where time went. The test asserts that a second identical search returns identical results at zero cost.

### Q12. Is the short-term facade a singleton?

Yes, via `get_short_term_memory()` / `reset_short_term_memory()`, so there is one Redis client per process shared with the rate limiter. The reset hook exists so tests can swap in `fakeredis` without monkeypatching module globals.

---

## Section 3 — Long-term memory (`memory/long_term.py`)

### Q13. What does one completed run write?

Three notes, in a fixed shape: `past_issue` (one line about what was wrong), `troubleshooting` (the **first three** steps tried), and `note` (what finally resolved it). Three steps rather than all of them: it is enough to recognise the approach next time, and it keeps the note readable for a human opening the customer record.

### Q14. Why scrub before storing?

Because customers paste secrets into tickets constantly. A note saying "card 4111 1111 1111 1111, password is…" would be stored *permanently*, turning a support ticket into a data-retention problem we created ourselves. Every note passes through `scrub()` from P7-4 before it is written — one implementation, so there is no second opinion about what counts as a secret. If a note was nothing but a secret, the marker `[REDACTED]` is kept and the value dropped: the record still says something sensitive was here.

### Q15. How does de-duplication work, and why does it matter?

Before writing, the facade checks whether this customer already has a note with the same content under the same kind, comparing whitespace- and case-normalised text. Without it, re-running a ticket duplicates its notes every time — the same sentence appears four times in a month and recall becomes useless. The demo checkpoint is CD-1002 run twice through approval: first run stores, second run reports `stored: 0, skipped: 2`.

### Q16. Why is de-duplication per customer *and* per kind?

Per customer, because two different customers can legitimately have the identical problem — the same wording for customer A must not be treated as a duplicate of customer B's note. Per kind, because "escalated to billing" as a past issue and as a resolution note are different facts about the same ticket. Only an exact repeat of the same text in the same slot for the same customer is skipped.

### Q17. Why is recall capped at ten notes?

Two reasons. The prompt budget: ten notes plus a bounded conversation fits comfortably in the context window, and a thousand notes would blow it. And the relevance curve: the ten most recent notes for a customer are almost always the useful ones — a 2019 login problem has no bearing on today's billing question. The cap is enforced in the facade (`MAX_RECALL_NOTES`), so no caller can ask for more, and `limit` is clamped rather than trusted.

### Q18. How do you guarantee notes never leak across customers?

Two mechanisms, and a test for each direction. Writes are always scoped: a note is inserted with exactly one `customer_id` and nothing derives it from the ticket. Reads are always filtered: the repository query is `WHERE customer_id = ?`, ordered by `created_at DESC`. A blank or `None` customer id returns `[]` rather than "everything" — the fail-safe direction. Tests check that a note written for customer A never appears when customer B is served, and that the same text for two customers stays two notes.

### Q19. Why is there no singleton for `LongTermMemory`?

Because it holds a session. A session is per-request state; a process-wide facade would share one transaction between concurrent requests, which produces cross-request rollbacks and, worse, writes attributed to the wrong request. The constructor takes the session the caller owns.

### Q20. What size limit is on a note?

`MAX_NOTE_LENGTH = 2000` characters, clamped after scrubbing. Without it, a note could be used as a filing service for a whole ticket body — which would both defeat the "one line about what was wrong" intent and store unredacted customer content the scrubber was never designed to review in bulk.

---

## Section 4 — The memory service (`memory/memory_service.py`)

### Q21. Why a third module when two facades already exist?

So the workflow does not have to know that two storage tiers exist, which one to read first, that a write must be scrubbed, or that the scratch copy must be cleared once the notes are durable. That is four pieces of storage knowledge; putting them in graph nodes means four places to get it wrong. CLAUDE.md §4.2 says the graph orchestrates and the layers implement, so the nodes are one line each.

### Q22. Why are `recall_customer` and `record_resolution` asymmetric?

Read is best-effort, write is honest. Recall never raises — a storage outage degrades the answer instead of failing the ticket — and it reports `available` per tier, so a thin answer is explainable afterwards. Record reports `stored` and `skipped` rather than swallowing them, because that number is operationally useful: on a re-run, `stored == 0, skipped > 0` is *proof* de-duplication works, and on a new ticket it is an alert that de-duplication is over-matching.

### Q23. What is the transaction boundary and why is it there?

`record_resolution` commits the notes **before** clearing the short-term state. If the process dies between the two, the worst case is durable notes plus an empty whiteboard — extra history, nothing lost. The reverse order would lose the notes entirely while the scratch copy is gone. Ordering an operation so its crash case is the safe case is the whole reason the boundary is explicit.

### Q24. When can `MemoryServiceError` be raised?

Only when the caller passes something unusable — a missing `customer_id`. A Redis or database failure is deliberately *not* an error: recall degrades to empty and a failed write is reported in the outcome. The exception exists so a programming mistake fails loudly, while an infrastructure problem fails quietly.

### Q25. How do tests inject a fake Redis?

Both service functions accept an optional `short_term` facade. Tests pass a `ShortTermMemory` built on `fakeredis.FakeRedis`, so there is no monkeypatching, no module-global surgery, and the production path is the same code the test exercises.

---

## Section 5 — Testing and operations

### Q26. How is the memory layer tested without Redis or a database?

Short-term tests use `fakeredis` in-process. Long-term tests use a per-test SQLite file created with `create_all`, seeded from `sample_data/`, so they exercise the real `customer_memory` table and the real repository. Nothing touches the network and no state leaks between tests — each test gets its own file and its own Redis.

### Q27. Tell me about a flaky test you had to fix.

The "newest notes come first" test wrote two notes and asserted the second came back first. It passed alone and failed in a full run: `created_at` is a wall-clock timestamp with microsecond resolution, and two writes in the same microsecond tie, so the `ORDER BY created_at DESC` result is arbitrary. The fix was in the test, not the code — assert the set of contents plus that the returned timestamps are genuinely non-increasing, which is what "newest first" actually promises when timestamps differ. Asserting an unspecified tie-break is the bug.

### Q28. How do you clear memory for one customer?

`LongTermMemory.clear(customer_id)` deletes only that customer's rows and returns the count; a test confirms another customer's notes survive. The short-term side is `clear_conversation` / `clear_workflow_state` per ticket, and otherwise keys expire on their own.

### Q29. What would you monitor in production?

Three signals. `stored == 0 && skipped > 0` on a *new* ticket means de-duplication is over-matching and recall will go dark. A rising rate of `available.long_term == false` means the database is failing and answers are quietly getting thinner. And cache hit rate on the retrieval path, which is the direct measure of whether the 300-second TTL is the right window.

### Q30. What is the growth profile of long-term memory?

Bounded per ticket, plateauing per customer: three notes per resolved ticket, ten recalled, no TTL on the table. It does not grow without limit the way a scratch tier would, because de-duplication removes repeats and recall is capped. The operational consequence is that `customer_memory` needs no retention policy in v1 — unlike the scratch tier, where retention is the TTL.

---

## Section 6 — Trade-offs and what we would do next

### Q31. What is the weakest part of this design?

De-duplication by exact text. It catches the same ticket re-run, which is the common case, but two genuinely different wordings of the same underlying problem become two notes, and recall will show both. The honest next step is semantic de-duplication — embed the note, compare against the customer's existing notes — but that adds a model call to every write and a new failure mode, so it is a phase-11-or-later decision, not a v1 one.

### Q32. Why is there no cache invalidation on re-index?

Because knowledge re-indexing is an admin action (P5), not a per-ticket event. Invalidating on write would mean tracking which cached keys came from which documents; a 300-second TTL bounds the staleness anyway, and a freshly indexed article is visible within five minutes without any invalidation machinery. Time-based invalidation is the cheapest thing that is correct.

### Q33. What would you change with more time?

Three things. Semantic de-duplication instead of exact text. A write-time cache invalidation hook so an admin re-index is visible immediately. And an explicit `available` health signal surfaced in the API, so an operator can see *right now* whether recall is degraded rather than inferring it from thin answers.