# Phase 5 — Infrastructure Design Evolution

*How the Phase 5 knowledge pipeline is wired, routed, and eventually containerised — component by component, with mermaid diagrams, from "three local files" to the deployed stack.*

> Phase 5's infrastructure story is unusual: the pipeline is deliberately **infrastructure-free** at first. It runs on files and nothing else, and only P5-4 attaches it to running infrastructure. Each diagram below shows one attachment step.

---

## Starting point — infrastructure after Phase 4

```mermaid
graph TB
    subgraph Host["Developer machine / single container"]
        BE["FastAPI :8000<br/>backend/app"]
        DB[(SQLite ./data/support.db<br/>or Postgres)]
        RD[(fakeredis in-process<br/>or Redis :6379)]
    end
    FE[Next.js :3000] -->|HTTP| BE
    BE --> DB
    BE --> RD
    subgraph NotYet["Not built"]
        VS[(vector store)]
    end
    style VS stroke-dasharray: 5 5
```

Ports in play: **:3000** frontend, **:8000** backend, **:6379** Redis. Phase 5 adds **no new port** until P5-4, and in demo mode even the vector store adds **no new process** (it's in-memory).

---

## P5-1 — The pipeline runs with zero infrastructure

This is the design point worth stating loudly: **P5-1 ships a component that needs no database, no server, no network, and no API key.**

```mermaid
graph LR
    subgraph CLI["One process, no services"]
        MD[/sample_data/knowledge_base/*.md/] --> LD[rag.loaders]
        LD --> CK[rag.chunking]
        CK --> IG[rag.ingest]
        IG --> OUT[/stdout: article + chunk counts/]
    end
    subgraph Env["What the command reads"]
        ENV[".env → SAMPLE_DATA_DIR<br/>(defaults to sample_data)"]
    end
    ENV -.-> MD
    style CLI fill:#e8f5e9
```

Wiring details:

| Concern | P5-1 answer |
|---|---|
| Entry point | `python -m rag.ingest` (module CLI, no package install needed) |
| Makefile routing | `make ingest` → `$(PY) -m rag.ingest --data-dir $(SAMPLE_DATA_DIR)` |
| Python path | `PYTHONPATH := .$(SEPARATOR)backend` exported by the Makefile, so `import rag...` resolves from repo root on Windows and POSIX alike |
| Interpreter | The Makefile's `PY` variable picks `.venv/Scripts/python.exe` (Windows) or `.venv/bin/python` (POSIX) — one decision, all targets |
| Config | Only `SAMPLE_DATA_DIR` (default `sample_data`); chunk sizes are module constants (`CHUNK_SIZE=900`, `CHUNK_OVERLAP=150`) mirrored in `.env.example` |
| Failure routing | Missing/broken KB → message on **stderr**, exit code **1**; success → exit **0** (CI- and Make-reliable) |
| Lint routing | `make lint` runs `ruff check backend rag` — the new top-level package is covered by the same gate |

Why this matters for infrastructure: a component that can run before any service exists can be **health-checked, seeded and demoed independently**. When P5-4 wired it into the stack, we knew the pipeline itself was sound and any failure belonged to the wiring, not the logic.

---

## P5-2 — Embeddings and vector store: in-process first, service second

P5-2 follows the project's established dual-mode pattern (the same one Redis uses): **demo mode runs in-process, cloud mode talks to a service.**

```mermaid
graph TB
    subgraph Demo["DEMO_MODE=true (default)"]
        A1[FastAPI :8000] --> V1[(in-memory vector store<br/>no port, no process)]
    end
    subgraph Cloud["Real deployment"]
        A2[FastAPI :8000] -->|HTTP :6333| Q[(Qdrant<br/>collection clouddesk_knowledge)]
    end
    style V1 fill:#e8f5e9
    style Q fill:#fff3e0
```

Configuration routing (all in `.env`, read by `Settings`):

```text
VECTOR_STORE=memory|qdrant      which backend
EMBEDDING_PROVIDER=fake|...     fingerprint generator (fake = hashed bag-of-words, 384 dims, deterministic)
EMBEDDING_DIMENSIONS=384        must equal the collection's dimension
QDRANT_URL / QDRANT_API_KEY     only when VECTOR_STORE=qdrant
QDRANT_COLLECTION=clouddesk_knowledge
```

Design rule inherited from Phase 3's Redis wiring: **blank config value = safe in-process fallback**. Nothing about the demo requires Qdrant to exist.

---

## P5-3 — Hybrid retriever: still one process

The retriever combines two search paths inside the same process — no new component, no new port:

```mermaid
graph LR
    Q[query text] --> S[semantic path<br/>vector store]
    Q --> K[keyword path<br/>BM25 — rank_bm25]
    S --> F[fusion + rerank<br/>+ category/tag filter]
    K --> F
    F --> E[Evidence[]]
    style F fill:#fff3e0
```

The only "infrastructure" fact here: the BM25 index is built in memory from the same chunk set the vector store holds. Both paths read the same source of truth, so they can never disagree about *what exists* — only about *what matters*.

---

## P5-4 — The pipeline joins the stack

Two attachments: the ingest command writes to the live store, and the API exposes the retriever.

```mermaid
graph TB
    subgraph API["FastAPI :8000"]
        R1["POST /api/v1/knowledge/search<br/>(any authenticated role)"]
        R2["POST /api/v1/knowledge/reindex<br/>(admin only — require_role)"]
        ING[rag.ingest full mode]
        RET[hybrid retriever]
    end
    subgraph Stores["Data stores"]
        VS[(vector store<br/>memory | qdrant)]
        DB[(support DB<br/>audit_logs, workflow_events)]
    end
    MI[make ingest] --> ING --> VS
    R1 --> RET --> VS
    R2 --> ING
    R1 -.audit.-> DB
    R2 -.audit.-> DB
    style VS fill:#e3f2fd
```

Routing notes:

- **Auth routing**: both routes sit behind the Phase 3 JWT middleware; `reindex` additionally passes `require_role(admin)` — the same gate that protects admin-only routes today.
- **Audit routing**: state-changing calls flow through the Phase 3 audit middleware into `audit_logs`, like every other mutation.
- **Request identity**: every call carries `X-Request-ID` (Phase 1 middleware), so a search that returned bad evidence is traceable in the logs.
- **The `rag/` boundary is unchanged**: the API layer calls the pipeline through a service; `rag/` still never imports repositories or ticket code.
- **Built as designed**: the lifespan bootstrap fills an empty in-memory store once at startup (a Qdrant collection is never touched), and the admin route reuses the same service-level reindex the CLI uses — one indexing path, three triggers (`make ingest`, startup, admin route).

---

## End-of-phase deployment view (docker compose, Phase 5 components)

How the whole stack looks containerised (the Phase 14 deployment shapes this in; Phase 5 decides the *shape*):

```mermaid
graph TB
    subgraph Compose["docker compose network: clouddesk"]
        FE["frontend :3000"]
        BE["backend :8000<br/>contains rag/ package"]
        Q[(qdrant :6333<br/>only when VECTOR_STORE=qdrant)]
        RD[(redis :6379)]
        PG[(postgres :5432)]
    end
    FE -->|/api/v1| BE
    BE -->|memory mode: none<br/>qdrant mode: http| Q
    BE --> RD
    BE --> PG
    JOB["one-off: docker compose run<br/>backend python -m rag.ingest"] --> BE
    style JOB stroke-dasharray: 5 5
```

| Component | Demo mode | Cloud mode | New port? |
|---|---|---|---|
| `rag/` pipeline | inside backend process | inside backend process | no |
| Vector store | in-memory (no process) | Qdrant container | :6333 (cloud only) |
| Embeddings | fake, in-process | provider API | no |
| Ingest | `make ingest` locally | one-off compose run / admin reindex route | no |

The design goal achieved: **adding the knowledge pipeline adds zero new containers and zero new ports in demo mode**, and exactly one optional container in cloud mode.

---

## Infra evolution summary

| Stage | New infra | Wiring mechanism | Failure routing |
|---|---|---|---|
| P5-1 | none | module CLI via Makefile `ingest` target; `PYTHONPATH` export | stderr + exit 1 |
| P5-2 | optional Qdrant | `VECTOR_STORE` env switch, blank = in-memory | config error at startup, not at query time |
| P5-3 | none | in-process fusion over the same chunk set | one path failing degrades, never crashes (design target) |
| P5-4 | API routes on :8000 | service layer; JWT + `require_role` + audit middleware | HTTP error contract from Phase 4 (one-sentence `detail`) |