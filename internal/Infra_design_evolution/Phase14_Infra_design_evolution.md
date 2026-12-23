# Phase 14 — Infra Design Evolution (Docker Networking, Wiring, Routing)

Phase 14 is the delivery phase: it is where the application stops being
"processes on my machine" and becomes **images, a compose network, cloud
scaffolds, and CI gates**. This document explains, per subtask, how the
pieces are wired, which ports they use, and which network boundary each
call crosses.

## Baseline before Phase 14: no containers at all

```mermaid
flowchart LR
    Browser[Browser] -->|http://localhost:3000| FE[Next.js dev server :3000]
    Browser -->|http://localhost:8000| BE[FastAPI uvicorn :8000]
    BE --> DB[(SQLite ./data/*.db on host disk)]
```

There was no Docker networking to explain: both processes shared the host
filesystem, and the frontend called the backend by `localhost` from the
browser. Phase 14 replaces this with container boundaries without changing
the application's ports or HTTP contract.

## P14-2 — The two images (backend + frontend)

### Backend image: multi-stage, non-root

```mermaid
flowchart LR
    subgraph Builder["builder stage (python:3.12-slim)"]
        B1[COPY pyproject.toml uv.lock] --> B2[uv sync --frozen --no-dev]
        B2 --> VENV[/app/.venv]
    end
    subgraph Runtime["runtime stage (python:3.12-slim)"]
        VENV --> R1[COPY --from=builder .venv]
        R1 --> R2[COPY backend agents rag memory integrations sample_data src]
        R2 --> R3[USER appuser uid 10001]
        R3 --> CMD[uvicorn backend.app.main:app :8000]
        R3 -.-> HC[HEALTHCHECK /health/live]
    end
```

Key wiring decisions:

- **Build context is the repo root.** The backend imports `agents/`,
  `rag/`, `memory/`, `integrations/` from the repo root, so
  `docker build -f backend/Dockerfile .` is the only correct invocation.
- **Only the venv crosses stages.** The runtime image has no `uv`, no pip
  cache, no build tools.
- **Non-root.** `USER appuser` (uid 10001) owns `/app/data`; the image
  creates that directory itself so a fresh container can write the demo
  SQLite databases.
- **Healthcheck** uses `python -c urllib` against `/health/live` — no
  `curl` needed in the slim image.

### Frontend image: standalone runner

```mermaid
flowchart LR
    D[deps: npm ci] --> B[builder: npm run build<br/>NEXT_PUBLIC_API_URL inlined]
    B --> S[.next/standalone + .next/static]
    S --> R[runner: USER node, node server.js :3000]
    R -.-> HC[HEALTHCHECK wget /]
```

`NEXT_PUBLIC_API_URL` is inlined at **build time** into the browser bundle
(`frontend/lib/api.ts`), so the build argument must be the URL the
*browser* will use (`http://localhost:8000` for the local stack) — not a
container name, which the browser cannot resolve.

## P14-3 — The compose stack: one network, healthy gates

```mermaid
flowchart TD
    subgraph Net["clouddesk-net (Compose default bridge network)"]
        FE[frontend :3000<br/>depends_on backend: service_healthy]
        BE[backend :8000<br/>depends_on redis: service_healthy]
        R[(redis :6379<br/>redis-server --appendonly yes)]
        V[(named volume: backend-data → /app/data)]
        VR[(named volume: redis-data → /data)]
    end
    Browser -->|http://localhost:3000| FE
    Browser -->|http://localhost:8000| BE
    FE -->|browser-side REST, Bearer JWT| BE
    BE -->|redis://redis:6379/0| R
    BE --> V
```

Routing and wiring, precisely:

| Hop | From → To | Address used | Why |
|---|---|---|---|
| Page load | Browser → frontend | `localhost:3000` (host port) | Published by Compose |
| API calls | Browser → backend | `localhost:8000` (host port) | `NEXT_PUBLIC_API_URL` inlined at build; browser cannot use container DNS |
| Short-term memory | Backend → Redis | `redis://redis:6379/0` (service name) | Container DNS on the compose network |
| Data persistence | Backend → `/app/data` | Named volume `backend-data` | Bind mounts would hand a root-owned host path to uid 10001 |

Startup order is enforced by health conditions, not sleeps: Redis answers
`redis-cli ping` first, then the backend answers `/health/live`, then the
frontend starts. `DEMO_MODE=true`, `LLM_PROVIDER=fake`, and an absolute
`DATABASE_URL` (`/app/data/support.db`) keep the stack offline and
writable.

## P14-4 — Cloud scaffolds and CI: same topology, three dialects

The Terraform scaffolds mirror the compose topology one-to-one — one
container service per app, Redis, Postgres replacing SQLite outside demo:

```mermaid
flowchart LR
    subgraph AWS["deployment/aws — ECS Fargate"]
        A1[ecs_service backend] --> A2[ecs_service frontend]
        A1 -.-> A3[ElastiCache Redis / RDS Postgres TODO]
    end
    subgraph Azure["deployment/azure — Container Apps"]
        Z1[container_app_environment] --> Z2[backend + frontend services]
    end
    subgraph GCP["deployment/gcp — Cloud Run"]
        G1[cloud_run_v2_service backend] --> G2[cloud_run_v2_service frontend]
    end
    subgraph K8S["deployment/kubernetes"]
        K1[Deployment+Service backend] --> K2[Deployment+Service frontend]
        K1 --> K3[StatefulSet redis]
    end
```

Every scaffold is marked `PLACEHOLDER` and ships **no backend block and no
credentials** — `terraform validate` checks the HCL only. CI
(`.github/workflows/`) validates the whole delivery surface on every push:
`test.yml` (offline pytest + frontend tests), `security.yml` (gitleaks +
CodeQL), `docker-build.yml` (both images, no push), `terraform-validate.yml`
(`init -backend=false` + `validate` per cloud), and a reusable
`_deploy.yml` that deliberately exits 1 until a caller and credentials
exist.

## P14-5 — Hygiene tests: the wiring contract, pinned

`backend/tests/deployment/test_deployment_hygiene.py` verifies the wiring
as static file checks (no Docker daemon): non-root `USER` in both
Dockerfiles, `HEALTHCHECK` present, compose services + healthy gates,
named volumes, the frontend build arg, `.env` untracked, `.env.example`
placeholder-only, Terraform + Kubernetes + workflow presence. If a wiring
decision changes, the test that pins it must change in the same commit.

## Final picture

```mermaid
flowchart TD
    Browser[Browser] -->|3000| FE[frontend container]
    Browser -->|8000| BE[backend container]
    BE -->|service DNS| R[(redis container)]
    BE --> V[(backend-data volume)]
    subgraph Scaffolds["Not yet running — scaffolds only"]
        TF[aws/azure/gcp Terraform] 
        K8S[kubernetes manifests]
    end
    subgraph CI["Validated on every push"]
        W[test, security, docker-build, terraform-validate]
    end
    W -.-> FE & BE & TF & K8S
```
