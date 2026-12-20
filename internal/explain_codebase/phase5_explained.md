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
  (next phase: STATION 4 turns the pieces into searchable meaning)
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

## Key numbers to remember

- **15** knowledge-base articles.
- **80** chunks they produce (the exact count is printed by `make ingest`).
- **900** characters per chunk, **150** overlap — the project's spec, for the human reasons above.
- **1** stamp on every chunk: `"Article title - heading"`.
- **0** database connections needed to run the pipeline.
- **23** tests, each one pinning a design decision.

---

## One-sentence summary

Phase 5-1 built the first three stations of the knowledge pipeline — a loader that reads the 15 help articles, a chunker that cuts them into 900-character, identity-stamped, stably-numbered pieces with 150 characters of overlap, and an ingest command that proves the whole chain works — so the next phase can make those pieces *findable* by meaning, and the AI can eventually answer every ticket with a quote instead of a guess.