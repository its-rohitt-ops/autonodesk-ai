# Phase 5 — Interview Q&A

*Questions a board (technical or mixed) can ask about the Knowledge Pipeline phase, with answers in plain but precise language. Answers assume the candidate built P5-1→P5-4.*

---

## Section 1 — Purpose and scope

**Q1. What problem does the knowledge pipeline solve?**
A support AI can only answer as well as the documents it can find. The platform ships with 15 help articles; the pipeline's job is to make them findable, quotable, and storable — so the AI (Phase 9) can answer a ticket with *evidence and a citation* instead of a guess.

**Q2. Why is Phase 5 called a "pipeline" when other phases aren't?**
Because its four sub-tasks are strictly sequential stations: load → chunk → index → retrieve. Each station's output is the next station's input, and each is tested alone before the next is built. Other phases (API, tools, agents) are parallel collections of independent components.

**Q3. What exactly did P5-1 deliver?**
Three things: a loader that parses the 15 markdown articles into standard records, a chunker that cuts each article into 900-character windows with 150-character overlap, stamped with an identity prefix and stable IDs, and an `ingest` command that runs the chain and reports counts (15 articles → 80 chunks). 23 tests cover it. Indexing, embeddings and the search API were P5-2/3/4 by design — and were delivered in that order.

**Q4. Why didn't you just store the whole articles and search them?**
Whole articles are noise. A 2,000-word article retrieved for "locked out" buries the 200 words that matter, makes the AI's job harder, and makes citations vague. Small chunks give precise retrieval and precise quotes — and the citation shape (`kb://mfa-recovery#s3`) is designed in from the start.

---

## Section 2 — Chunking design

**Q5. Why 900 characters and 150 overlap specifically?**
They're the project spec (CLAUDE.md §8), chosen for human reasons: ~900 characters is a paragraph-to-section — enough context to make sense standalone, small enough to quote. The 150-character overlap guarantees a sentence sitting on a window boundary appears whole in *both* neighbouring chunks, so no thought is amputated mid-sentence.

**Q6. Why split at headings at all, if you're windowing anyway?**
Headings are the author's own semantics — they mark topic boundaries. Windowing at arbitrary character counts could cut a section in half across topics. Splitting first means windows never straddle two different headings, and each chunk's `heading` field stays truthful (which matters for filtering and display).

**Q7. What is the identity prefix and why is it on *every* chunk?**
Every chunk's text starts with `"Article title - heading"`, e.g. `MFA Recovery - MFA lockout policy`. Each chunk will be searched and retrieved *alone*, with no memory of its article. Without the stamp, a middle window like "…then contact your administrator" is an anonymous fragment that could be quoted as a standalone answer. We initially stamped *before* windowing, so only the first window of a long section kept it; a test caught this, and stamping now happens after windowing.

**Q8. How are chunk IDs formed, and why does stability matter?**
`kb://<slug>#s<n>` — article slug plus section index, assigned in sorted-file order. Stability means re-processing an article later produces the *same* IDs, so P5-4's reindex can replace old chunks instead of piling up duplicates — which the reindex tests verify by reindexing twice and asserting the count is unchanged. It also matches the evidence `source` shape the agents will cite.

**Q9. What happens with an article that has no headings, or an empty section?**
An article with no headings becomes one implicit section (the whole body), windowed like any other. Empty sections are skipped silently — a heading with nothing under it produces no chunk rather than an empty one. Both cases are tested.

**Q10. What if one section is enormous — say 20,000 characters?**
It windows cleanly: 900-character pieces on a 750-character stride (900 − 150 overlap), each still carrying the identity prefix, each capped at 900 characters. There's no upper limit on section size; the window count simply grows.

---

## Section 3 — Loader and layering

**Q11. Why does the loader re-implement front-matter parsing instead of importing the seed service's parser?**
A deliberate layer rule: CLAUDE.md §4.2 says the RAG layer must not know about tickets — and the seed service *is* ticket-coupled. Keeping `rag/` self-contained means `make ingest` runs on a fresh clone with no database, no backend, no network. The cost is a small duplicated parser; the benefit is a component that can be tested and demoed in isolation.

**Q12. What is front matter and how is it parsed?**
The `--- … ---` metadata block at the top of each markdown file (title, category, tags, summary). The loader parses it with YAML when available and falls back to a minimal `key: value` / `key: [a, b]` parser otherwise — so a missing dependency degrades parsing quality, never availability. A file with *no* front matter still loads: the title falls back to a humanised file name.

**Q13. Why sorted file order?**
Determinism. Chunk IDs depend on position; two machines reading files in different orders would disagree on IDs, breaking the replace-not-duplicate guarantee. Sorted order makes same-input-same-output true across OSes and filesystems.

**Q14. What does the loader do with the summary?**
It keeps it as metadata *and* prepends it to the body if the body doesn't already contain it — so an article whose most quotable sentence is its summary still has that sentence inside a chunk.

---

## Section 4 — Ingest command and ops

**Q15. What does `make ingest` actually do today?**
It runs `python -m rag.ingest --data-dir sample_data`: loads all 15 articles, chunks them, prints one line per article plus `articles: 15  chunks: 80`. By default it's a dry run — nothing is stored; `--index` writes the chunks to the configured vector store. The admin API route (`POST /knowledge/reindex`) runs the same load → chunk → embed → upsert path server-side.

**Q16. How does the command signal failure?**
Exit code 0 on success; exit code 1 with the reason on stderr when the knowledge-base directory is missing or unreadable. That makes it reliable from Makefiles and CI — no parsing stdout, just the exit code.

**Q17. Why is `rag/` a top-level package rather than under `backend/app`?**
It mirrors the folder layout in CLAUDE.md §4.3 and enforces the boundary physically: `rag/` sits beside `backend/`, `agents/`, `memory/` — packages the layer rules say must not import each other's internals. A top-level package makes "the RAG layer doesn't know about the backend" visible in the directory tree, not just in a doc.

**Q18. Where do chunk size and overlap come from at runtime?**
Module constants (`CHUNK_SIZE=900`, `CHUNK_OVERLAP=150`) in `rag/chunking.py`, mirrored in `.env.example` as documented defaults. They're also function parameters, so tests can exercise the windowing on tiny inputs without monkeypatching.

---

## Section 5 — Testing

**Q19. How many tests and what do they prove?**
23. They pin decisions, not smoke: all 15 articles load; front matter parses; a label-less file falls back; order is deterministic; a missing directory raises; cuts happen at headings; every chunk carries the prefix; the prefix isn't doubled; 900/150 windows hold with real overlap; IDs are stable and unique; the real KB chunks cleanly; the MFA question finds the MFA article; the CLI exits 0/1; and edge cases (unicode, empty sections, pre-heading text) behave.

**Q20. Tell us about a bug your tests caught.**
The prefix bug (Q7): stamping before windowing meant only the first window of a long section carried the identity prefix. `test_every_chunk_carries_the_prefix` — which asserts *every* chunk of a long section starts with the stamp — failed on chunk #2. The fix was structural (window first, stamp each window), and the test now guards the invariant permanently. It's a good story because the bug was invisible in happy-path demos: short articles were fine; only long sections were affected.

**Q21. How do the tests stay deterministic and offline?**
No network, no database, no sleeps, no real embeddings. The test fixture copies the real `sample_data` into a temp directory so tests never mutate the repo's data and never depend on it growing. Synthetic inputs (tiny chunk sizes, unicode text, empty sections) exercise boundaries the real KB doesn't contain.

---

## Section 6 — Design evolution (what each sub-task built)

**Q22. What comes next and why this order?**
P5-2 built embeddings + vector store (fake, deterministic, 384-dim hashed bag-of-words; in-memory in demo, Qdrant in cloud). P5-3 built the hybrid retriever — semantic + BM25 keyword search fused, because meaning alone misses exact terms ("HTTP 429") and keywords alone miss synonyms ("locked out" vs "MFA"). P5-4 built full ingest + the knowledge API with an admin-gated reindex route. The order was forced: you can't search what you haven't indexed, and you can't index before chunks exist.

**Q23. Why was `rank-bm25` added to the dependencies in P5-1 if nothing uses it yet?**
The library *choice* is a design decision that belongs with the pipeline design, made once and recorded in the lockfile — but no P5-1 code imports it. When P5-3 lands, the dependency is already pinned, tested by the platform's install, and reviewed; it doesn't arrive as a surprise in a later PR.

**Q24. How will reindexing work without duplicating data?**
Stable chunk IDs (Q8) make it an upsert: P5-4's reindex loads → chunks → upserts by ID into the store. Unchanged articles produce identical IDs and overwrite themselves; deleted articles' chunks can be detected by ID absence. The admin route (`POST /knowledge/reindex`) is gated by the existing `require_role(admin)` dependency — the same gate that protects admin-only routes since Phase 3.

**Q25. What's the biggest risk in the phase as a whole?**
Chunk quality: if the 900/150 recipe produces chunks that are technically valid but semantically useless (a chunk that's all boilerplate, or a step without its context), retrieval fails no matter how good the vector store is. That's why P5-3's exit criteria include retrieval-quality checks against the demo queries ("locked out after MFA" must find `mfa-recovery`), not just "the search endpoint returns 200."

---

## Quick-fire round

**Q26. One-sentence answer: what is RAG?**
Retrieval-Augmented Generation: instead of the AI answering from memory, the system first *retrieves* relevant documents and hands them to the AI with the question — so answers are grounded and citable.

**Q27. What is an embedding?**
A list of numbers (here, 384) that captures a piece of text's *meaning*, so "locked out" and "MFA lockout" land near each other even though they share no words.

**Q28. Semantic vs keyword search — one difference each way?**
Semantic finds *synonyms* but can miss exact codes ("429"); keyword finds *exact terms* but misses paraphrases. The hybrid retriever runs both and fuses the results.

**Q29. What is BM25?**
A classic keyword-scoring formula: a chunk scores high if it contains the query's rare words, weighted by how often they already appear across the corpus. It's the "keyword half" of the hybrid retriever.

**Q30. Why does the pipeline run in demo mode with no API key?**
Because F14 (offline demo) is a hard requirement: every external dependency — LLM, embeddings, vector store, Redis — has a deterministic in-process fallback. A recruiter can clone the repo, run `make ingest`, and see 15 articles / 80 chunks with nothing installed but Python.