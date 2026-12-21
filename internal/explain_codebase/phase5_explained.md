# Phase 5 — The Knowledge Pipeline (Explained Simply)

*Written for an interview board. No jargon — every piece is described with an everyday picture.*

---

## What Phase 5 is, in one sentence

We built the platform's **memory of "how to fix things"**: 15 help articles that the system can read, understand, cut into searchable pieces, and later hand to the AI with a citation.

Phase 4 gave the platform a way to *receive* tickets. Phase 5 gives it a way to *answer* them — because you can't answer well unless you know where the answers live.

---

## The problem in everyday words

Imagine a new support agent on their first day. A customer writes:

> "My whole team got locked out after changing phones."

The new agent doesn't know what to do. There's a help-centre with 15 articles, but they're long documents. Reading all 15 articles takes 20 minutes. The customer has been waiting 4 minutes.

Three things have to happen before anyone can answer:

1. **Find** the right article (the MFA / two-step verification one).
2. **Find the right part** of that article (the "locked out" section, not the "how to set up" section).
3. **Quote it accurately** — so the customer knows the advice is official, not guessed.

This phase builds the plumbing that makes all three fast and reliable. It is deliberately built as a **pipeline** — a chain of stations, each doing one job well — because each station is tested on its own before the next one is built.

```text
  15 help articles (files on disk)
        │
        ▼
  STATION 1 · LOADER      — read each file, keep its title and tags
        │
        ▼
  STATION 2 · CHUNKER     — cut each article into small, labelled pieces
        │
        ▼
  STATION 3 · INGEST REPORT — count what we have (the "make ingest" demo)
        │
        ▼
  STATION 4 · FINGERPRINTS — turn each piece into a searchable meaning-tag
        │
        ▼
  STATION 5 · THE LIBRARY SHELF — store the tagged pieces for search
        │
        ▼
  STATION 6 · THE FINDERS — search by both meaning AND exact words
        │
        ▼
  STATION 7 · THE SERVING COUNTER — the API: search + admin "re-shelve"
```

---

## Station 1 — The Loader (`rag/loaders.py`)

### What it does

It reads the 15 help articles and turns each one into a tidy, standard package: **slug** (the file's machine name), **title**, **body**, **category**, **tags**, and **summary**.

Think of it as a librarian who takes every book off the shelf, checks the label on the spine, and puts it in a uniform box.

### The label on the spine (front matter)

Each article file starts with a small block of metadata between two dashed lines:

```text
---
title: MFA Recovery
category: login_issue
tags: [mfa, backup codes, lockout]
summary: How MFA lockout works and how backup codes unlock it.
---
```

This is called **front matter**. It's a label the librarian reads before opening the book. The loader reads it carefully — and if a file has *no* label, it doesn't crash; it invents a sensible title from the file name. One sloppy file shouldn't take down the whole help centre.

### One deliberate choice: the loader doesn't talk to anything else

The same 15 articles are *also* used by the database seeding code (a different part of the system). It would be tempting for the loader to borrow that code. We deliberately didn't.

Why? Because this project has a house rule: **the knowledge pipeline must not know about tickets, databases, or the backend.** It should work standalone — from files on disk, with no database running. That's why `make ingest` works on a fresh clone with nothing set up. A component that needs half the system to run is a component nobody can test, demo, or trust.

### The "sorted order" detail that matters

The loader reads files in **alphabetical order**, every time, on every machine. This sounds trivial. It's actually load-bearing: later phases assign each piece a fixed ID based on its position. If two machines read files in different orders, they'd disagree on the IDs — and "update the existing pieces" would turn into "create duplicates." Same input → same output, always.

---

## Station 2 — The Chunker (`rag/chunking.py`)

This is the heart of the phase.

### Why we can't search whole articles

Suppose we store the MFA article as one big block of text. A customer says "I'm locked out." The system finds the article — good. But then it has to hand the AI the *entire* article: how to set up MFA, how to reset it, how to add backup codes, how to contact support… 2,000 words of which 200 matter.

Two problems: the AI gets distracted, and the citation becomes useless ("see article?" — *which part?*).

The fix is **chunking**: cut long articles into small pieces that each stand on their own.

### How a chunk is made — the recipe

The chunker follows four steps, in this exact order:

1. **Cut at the headings.** Help articles are written with headings (`## MFA lockout policy`). The chunker cuts the article at those headings. Anything before the first heading becomes its own piece too (the "intro").
2. **Window the long sections.** If a section is still too long — bigger than **900 characters** — it's sliced into overlapping windows: each window is 900 characters, and each one starts **150 characters before** the previous one ended. That 150-character overlap is the important bit: if a sentence happens to sit exactly on a cut, it still appears whole in *both* pieces. Nothing gets amputated mid-thought.
3. **Stamp every piece with its identity.** Every chunk's text begins with:

   ```text
   MFA Recovery - MFA lockout policy
   ```

   Article title, then heading. Why? Because each piece will later be searched *on its own*, with no memory of the article it came from. A chunk that says "enter the code from your authenticator app" is meaningless alone. The same chunk stamped "MFA Recovery - MFA lockout policy" is a self-contained, quotable answer.
4. **Give it a permanent ID.** Each chunk gets an ID like `kb://mfa-recovery#s3` — article name, then section number. Same article, same text → same IDs, every run. That means re-processing an article later *replaces* its old pieces instead of piling up duplicates.

### The 900/150 numbers

They're the project's spec (CLAUDE.md), but the reasoning is human:

- **Too small (200 chars):** a chunk might contain a step without its context. The AI gets half a recipe.
- **Too large (5,000 chars):** we're back to handing over the whole article — noise, cost, and vague citations.
- **900** is roughly a paragraph-to-section: enough context to make sense alone, small enough to quote.
- **150 overlap** guarantees no sentence is ever cut in half across the boundary.

### Why "every chunk carries the prefix" is a test, not a detail

One of the 23 tests asserts that *every single chunk* — including the third, fourth, fifth window of a very long section — starts with the title-and-heading stamp. We got this wrong at first: the stamp was applied before slicing, so only the first window of a long section carried it, and the later windows were anonymous fragments. A fragment like "…then contact your administrator" retrieved from the MFA article would be quoted to the customer as a standalone answer. The test caught it, and now the stamp is applied *after* slicing. This is exactly the kind of bug that phases exist to catch.

---

## Station 3 — The Ingest Report (`rag/ingest.py`)

`make ingest` is the demo checkpoint for this phase. Run it, and you get:

```text
knowledge base: sample_data/knowledge_base
  api-rate-limits                     4 chunks
  billing-refunds                     3 chunks
  ...
articles: 15  chunks: 47
```

It reads every article, chunks every article, and prints the counts. **Nothing is stored yet** — that's the next phase's job (the vector store). This phase's job is to prove the pipeline works end to end and to give the recruiter a single command that shows it.

The command also behaves like a good citizen in automation: exit code 0 on success, 1 on a broken or missing knowledge base, with the reason on the error line. So CI pipelines and scripts can rely on it.

(The real numbers today: 15 articles → **80 chunks**. The article with the most chunks is `api-rate-limits` with 7; the shortest is `external-sharing` with 4.)

---

## What the 23 tests cover

The tests aren't "does it run" tests. Each one pins a decision:

| Decision | Test that proves it |
|---|---|
| All 15 articles load | `test_loads_fifteen_articles` |
| The label (front matter) is parsed correctly | `test_front_matter_parsed` |
| A file with no label doesn't crash | `test_title_falls_back_to_slug` |
| Reading order is stable | `test_deterministic_sorted_order` |
| A missing folder fails loudly, not silently | `test_missing_dir_raises` |
| Cuts happen at headings | `test_split_on_headings` |
| Every chunk is stamped with its identity | `test_every_chunk_carries_the_prefix` |
| The stamp isn't printed twice | `test_no_double_prefix_when_body_starts_with_heading` |
| 900/150 windows hold on long sections | `test_long_section_uses_900_150_windows` |
| IDs are stable and unique | `test_ids_are_stable_and_unique` |
| The real knowledge base chunks cleanly | `test_real_kb_chunk_counts_and_invariants` |
| The MFA question finds the MFA article | `test_mfa_article_stays_retrievable_by_heading` |
| `make ingest` reports counts and exits cleanly | `TestIngestDryRun` |
| Edge cases: unicode, empty sections, intro text | `TestChunkingEdgeCases` |

---

## How it all fits together

```text
  sample_data/knowledge_base/*.md   (15 articles, written by us)
        │
        │  Station 1: loaders.py
        ▼
  15 KBArticle records   (slug, title, body, category, tags)
        │
        │  Station 2: chunking.py
        ▼
  ~80 KBChunks          (900 chars, 150 overlap, identity-stamped, fixed IDs)
        │
        │  Station 3: ingest.py  (make ingest)
        ▼
  The report: "articles: 15  chunks: 80"   + exit code 0

  ─────────────────────────────────────────────────────────
  NEXT PHASE (P5-2): turn each chunk into a searchable "fingerprint"
  and store it — so "locked out after changing phones" finds
  kb://mfa-recovery#s3 with one sentence of proof attached.
```

---

## What Phase 5-1 gives us

| Before P5-1 | After P5-1 |
|---|---|
| 15 articles existed but nothing could read them | A loader turns them into standard records |
| "How do we search help docs?" — vague idea | A concrete chunking recipe: headings → 900/150 windows → stamped |
| Long answers would overwhelm the AI | Every piece is small, self-contained, quotable |
| Duplicate data on re-index — feared | Stable IDs make re-indexing a replace, not a pile-up |
| `make ingest` was a stub | `make ingest` works and reports 15 articles / 80 chunks |
| The RAG layer's independence — a rule | Proven: it runs with no database, no backend, no network |

---

## Station 4 — The Fingerprints (`rag/embeddings.py`)

### What it does

Every chunk gets turned into a **fingerprint**: a list of 384 numbers that capture *what the chunk is about*. Two pieces of text that mean similar things get similar fingerprints — even if they share no words.

Think of it like a scent. "Locked out after changing phones" and "MFA recovery via backup codes" share no keywords, but they smell like the same topic — security, access, recovery.

### Why "fake" is the right word here

The real fingerprint-maker would be an AI service (it costs money and needs the internet). For the demo we built a **local, deterministic** one: it counts which words appear and hashes them into fixed slots. Same text in → same fingerprint out, every time, on every machine, with zero cost. The code is structured so swapping in a real AI fingerprint-maker later means changing *one setting*, not rewriting the pipeline.

One honest guard: if a fingerprint has the wrong number of slots (someone changes the setting wrongly), the store refuses it loudly instead of quietly storing garbage.

---

## Station 5 — The Library Shelf (`rag/vector_store.py`)

### What it does

The shelf is where tagged pieces live so they can be searched. When you search, the system fingerprints your question and looks for the pieces with the **closest fingerprints** — that's "search by meaning."

Two shelves are available, chosen by one setting:

- **The whiteboard shelf (demo):** everything lives in the program's own memory. No software to install, starts instantly — but it's wiped when the program restarts, so on startup the system automatically re-shelves all 15 articles if the shelf is empty.
- **The real bookshelf (cloud):** a proper database (Qdrant) that remembers across restarts.

The design rule: everything above the shelf talks to a *generic* shelf interface. The pipeline never knows or cares which shelf it got — that's why the same code runs on a laptop and in the cloud.

### The startup detail

Because the whiteboard shelf empties on every restart, the backend now checks it at startup: empty shelf → re-shelve the 15 articles (about two seconds); full shelf → touch nothing. A real bookshelf is never touched by this check. If the articles folder were ever broken, the server still starts — search just finds nothing, instead of taking the whole platform down.

---

## Station 6 — The Finders (`rag/retriever.py`)

### The two failure modes

Search alone can fail in two opposite ways:

1. **Meaning-only search** misses exact terms. A customer writes "HTTP 429 errors." A passage about rate limits might not use the phrase "429", so meaning-only search can rank it low.
2. **Keyword search** misses synonyms. A customer writes "locked out after changing phones." An article that only says "MFA" and "authentication" contains none of those words — keyword search finds nothing.

### The fix: two finders, one referee

The retriever runs **both finders at once**, then a referee merges the two result lists into one ranking (a technique called reciprocal-rank fusion — if something appears near the top of *either* list, it moves up overall). There are three modes:

- **hybrid** (default) — both finders + referee. The safe, everyday choice.
- **semantic** — meaning finder only.
- **keyword** — exact-words finder only.

Whichever finder wins, the output is the same **evidence record**: the quote, its article title, the exact source address (`kb://mfa-recovery#s3`), the section heading, and a confidence score. That record is what the AI will cite — the citation and the evidence are one object, so a cited answer can never be an uncited guess.

---

## Station 7 — The Serving Counter (`backend/app/api/knowledge.py` + `knowledge_service.py`)

### What it does

This is the phase's connection to the running platform — two doors through the API:

1. **`POST /knowledge/search`** — any signed-in person (even a viewer) sends a question; the system answers with ranked evidence: quotes, sources, scores, and how long it took. Sensible limits: the question can't be empty, at most 20 results per search.
2. **`POST /knowledge/reindex`** — **admin only.** Rebuilds the whole shelf from the article files. Agents and viewers get a clean "insufficient role" refusal. This is the "re-shelve everything" button — safe because stable IDs mean it *replaces* the old pieces instead of duplicating them.

### The house rule held

The route code is deliberately thin: it validates the request and forwards. All the thinking stays in the pipeline (`rag/`) and one small service in the middle. The service never touches the ticket database — the pipeline still doesn't know tickets exist. That's the rule Phase 5 was built on, and it held to the very last route.

### What the tests prove

The 16 new API tests pin the contract: search returns the right shape, the MFA question finds the MFA article in the **top 3** (the phase's exit criterion), bad inputs get 400s, viewers can search, only admins can reindex, no token means 401 — and after a reindex, search still works with the same counts.

---

## Key numbers to remember

- **15** knowledge-base articles.
- **80** chunks they produce (the exact count is printed by `make ingest`).
- **900** characters per chunk, **150** overlap — the project's spec, for the human reasons above.
- **1** stamp on every chunk: `"Article title - heading"`.
- **384** numbers per fingerprint — the size chosen once, in the settings, so every machine agrees.
- **2** search finders (meaning + keywords) merged by one referee; **3** modes: hybrid, semantic, keyword.
- **2** API doors: search (any role) and reindex (admin only).
- **0** database connections needed to run the pipeline.
- **39** tests for the whole phase (23 for stations 1–3, 16 for the API), each pinning a decision.

---

## One-sentence summary

Phase 5 built the platform's memory of "how to fix things": a loader that reads the 15 help articles, a chunker that cuts them into small stamped pieces with stable IDs, a deterministic fingerprint-maker and vector shelf that make the pieces findable by meaning, a hybrid retriever that merges meaning and keyword search into cited evidence, and an API — search for everyone, reindex for admins — so a future AI agent can answer every ticket with a quote instead of a guess.