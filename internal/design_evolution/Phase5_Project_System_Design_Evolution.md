# Phase 5 — Project System Design Evolution

*How the CloudDesk system design evolves through the Knowledge Pipeline phase (P5-1 → P5-4), from the first simple loader to the full hybrid retrieval design.*

> Phase 5 is the only phase in the plan that is a **pipeline**: its four sub-tasks build on each other in a fixed merge order (P5-1 → P5-2 → P5-3 → P5-4). Every diagram below therefore shows the design *growing one station at a time*, and each sub-task's diagram is a strict superset of the previous one.

---

## Starting point — what exists before Phase 5

After Phases 1–4 the system can receive tickets, store them, secure them, and answer questions about them — but it cannot *answer* a ticket. The AI workflow (Phase 9) will need evidence; Phase 5 builds where evidence comes from.

```mermaid
graph LR
    subgraph Existing["System after Phase 4"]
        FE[Frontend :3000] -->|REST /api/v1| BE[FastAPI :8000]
        BE --> DB[(SQLite / Postgres)]
        DB --> TA[(tickets, customers,<br/>support_articles table —<br/>written but never searched)]
    end
    style TA stroke-dasharray: 5 5
```

Note the dashed `support_articles` table: the 15 knowledge articles already sit in the database (written by the Phase 2 seed), but nothing reads them. Phase 5 builds the read side — as a standalone pipeline that must not depend on the database (CLAUDE.md §4.2: the RAG layer "must not know about tickets").

---

## P5-1 — Knowledge articles and chunking

### Beginning of the sub-task: the naive design

The obvious first idea is "just store whole articles and search their text." The design problem it creates:

- A 2,000-word article is one blob → the AI gets noise, citations are vague.
- Searching by keyword only → "locked out after changing phones" matches nothing that says "MFA."

So the design starts with a decision: **articles must be cut into small, self-contained, stably-identified pieces before anything else.**

### The design we built

Three stations, each a pure function of its input — no I/O beyond reading files, no database, no network:

```mermaid
graph TD
    subgraph P5_1["Phase 5-1 design (built)"]
        KB[/sample_data/knowledge_base/*.md<br/>15 articles/] --> L[rag/loaders.py<br/>load_article_files]
        L -->|KBArticle × 15| C[rag/chunking.py<br/>chunk_article]
        C -->|KBChunk × 80| I[rag/ingest.py<br/>build_chunks / ingest_dry_run]
        I --> R[stdout report<br/>articles: 15  chunks: 80]
        I -->|exit 0 / 1| CI[make ingest / CI]
    end
    style P5_1 fill:#e8f5e9
```

Design decisions visible in the diagram:

| Decision | Design consequence |
|---|---|
| Loader is self-contained (no `seed_service` import) | `rag/` runs with no database → testable and demoable standalone |
| Sorted file order | Deterministic chunk IDs across machines |
| Chunk = heading-split → 900/150 windows → identity prefix | Every chunk is quotable alone; overlap never amputates a sentence |
| IDs `kb://<slug>#s<n>` | Re-index = replace, never duplicate; same shape as evidence `source` |
| CLI exit codes 0/1 | `make ingest` and CI can rely on it |

### The chunk contract (the data design of this sub-task)

```mermaid
classDiagram
    class KBArticle {
        +str slug
        +str title
        +str body
        +str category
        +tuple tags
        +str summary
        +source() str  "kb://<slug>"
    }
    class KBChunk {
        +str id  "kb://<slug>#s<n>"
        +str article_id
        +str title
        +str heading
        +str text  "prefix + ≤900 chars"
        +str category
        +tuple tags
        +evidence_source() str
    }
    KBArticle "1" --> "many" KBChunk : chunk_article()
```

`KBChunk` is deliberately shaped like a future *evidence* record: `id`, `article_id`, `text`, plus the metadata (`category`, `tags`) that the retriever will filter on in P5-3. The design anticipated its consumer without building it.

---

## P5-2 — Vector store and fake embeddings

The design grows one station. Chunks get turned into **fingerprints** (embeddings) and stored in a vector store so they can be found by *meaning*, not keywords.

```mermaid
graph TD
    subgraph P5_2["Phase 5-2 design (built)"]
        KB[/knowledge_base/*.md/] --> L[loaders] --> C[chunking]
        C -->|KBChunk × 80| E[embedding provider<br/>fake: hashed bag-of-words,<br/>384 dims, deterministic]
        E --> VS[(vector store<br/>memory in demo /<br/>Qdrant in cloud)]
        VS -->|search by meaning| API[POST /knowledge/search]
    end
    style P5_2 fill:#e3f2fd
    style VS stroke-dasharray: 5 5
```

What P5-1 already fixed for P5-2:

- **Stable chunk IDs** → the store can upsert by ID; reindexing replaces, not duplicates.
- **`EMBEDDING_DIMENSIONS=384` in `.env.example`** → the collection dimension is a config decision now, not an accident later.
- **`category`/`tags` on every chunk** → filtered search comes free in P5-3.

---

## P5-3 — Hybrid retriever

Meaning alone misses exact terms ("HTTP 429"), keywords alone miss synonyms ("locked out" vs "MFA"). The design merges both:

```mermaid
graph TD
    subgraph P5_3["Phase 5-3 design (built)"]
        Q[query] --> SEM[semantic search<br/>vector store]
        Q --> KW[keyword search<br/>BM25 — rank_bm25 dep added in P5-1]
        SEM --> RR[reciprocal-rank fusion<br/>rerank + filter by category/tags]
        KW --> RR
        RR -->|Evidence[] with kb:// source| AGENT[Knowledge Agent — Phase 9]
    end
    style P5_3 fill:#fff3e0
```

Note the dependency: **`rank-bm25` was added to `pyproject.toml` in P5-1** (one deliberate forward step — the library choice is a design decision made once), but no P5-1 code imports it.

---

## P5-4 — Ingest command and knowledge API

The final design connects the pipeline to the running system: `make ingest` writes chunks to the live vector store, and the knowledge API exposes search + admin reindex.

```mermaid
graph TD
    subgraph P5_4["Phase 5-4 design (built)"]
        MI[make ingest] --> ING[rag/ingest.py<br/>full mode: load→chunk→embed→upsert]
        ING --> VS[(vector store)]
        API1[POST /knowledge/search] --> RET[hybrid retriever] --> VS
        API2[POST /knowledge/reindex<br/>admin only] --> ING
        VS --> EV[Evidence with citations<br/>consumed by Phase 9 agents]
    end
    style P5_4 fill:#fce4ec
```

---

## End-of-phase design (Phase 5 complete)

```mermaid
graph LR
    subgraph Phase5["Phase 5 — Knowledge Pipeline (final)"]
        KB[/15 KB articles/] --> LO[loaders] --> CH[chunking<br/>900/150, stamped]
        CH --> EM[embeddings] --> VS[(vector store)]
        VS --> HYB[hybrid retriever<br/>semantic + BM25]
        HYB --> EV[Evidence + citations]
        EV --> P9[Phase 9 Knowledge Agent]
        ADMIN[admin reindex] -.-> LO
    end
    subgraph Outside["Untouched by design"]
        BE[Phase 4 API] 
        DB[(database)]
    end
    Phase5 -.->|consumes, never imports| BE
    style Phase5 fill:#e8f5e9
```

The boundary line is the design's most important feature: the whole pipeline can be run, tested, and demoed (`make ingest`) with the backend stopped and the database empty — and when it *is* connected (P5-4), it connects through services and the API, never by importing tickets or repositories into `rag/`.

---

## Design evolution summary

| Stage | Design state | New component | Key design decision |
|---|---|---|---|
| Pre-P5 | Articles stored, never read | — | RAG must not know about tickets || P5-1 | Files → records → chunks → report | `rag/loaders.py`, `rag/chunking.py`, `rag/ingest.py` | Heading-split 900/150 windows, identity prefix on every chunk, stable `kb://` IDs, standalone pipeline |
| P5-2 | + fingerprints + store | `rag/embeddings.py`, `rag/vector_store.py` | Deterministic fake embeddings; 384 dims in config; generic store protocol (memory in demo, Qdrant in cloud) |
| P5-3 | + findability | `rag/retriever.py` | Semantic + BM25 fusion; `rank-bm25` chosen in P5-1; Evidence carries its own citation |
| P5-4 | + live system | full ingest, `backend/app/services/knowledge_service.py`, `backend/app/api/knowledge.py` | Reindex is admin-gated; lifespan bootstrap fills an empty store once; replace-not-duplicate via stable IDs; routes stay thin — no ticket/DB imports into `rag/` |