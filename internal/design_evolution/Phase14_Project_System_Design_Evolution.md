# Phase 14 — Project System Design Evolution

Phase 14 (Evaluation and delivery) does not add a new feature. It adds the
**quality gate** and the **delivery surface** around the system Phases 1–13
built. This document traces how the design grew from "we have a working
app" to "we have a measured, packaged, honestly-documented app".

## Starting point: the app exists, but nothing proves it

At the start of Phase 14 the system was complete end-to-end (Phases 1–13)
but unmeasured and unpackaged:

```mermaid
flowchart LR
    subgraph LocalDev["Developer machine only"]
        FE[Next.js :3000] -->|REST| BE[FastAPI :8000]
        BE --> DB[(SQLite ./data/*.db)]
    end
    BE -.->|no quality gate| X1[Unproven classification]
    BE -.->|no packaging| X2[Cannot be delivered as a unit]
```

Two gaps, exactly the two halves of this phase:

1. **No quality bar** — the rules and the RAG pipeline had unit tests, but
   no end-to-end measurement against the 13-case dataset.
2. **No delivery surface** — no images, no compose stack, no cloud
   scaffolds, no CI.

## P14-1 — From "tests exist" to "a threshold fails the build"

The first design was the naive one: score the dataset, print the numbers,
and eyeball them. That is not a gate — a human has to remember to look.

```mermaid
flowchart LR
    D[datasets/eval_cases.json] --> S[score_case]
    S --> M[EvalReport.metrics]
    M --> E[eyeball the numbers]
```

The final design makes the threshold the test. `backend/tests/evaluation/`
replays every case through the real `rule_category`, the real
`HybridRetriever`, the real `KnowledgeAgent` and the real
`ResolutionAgent` (with the offline fake provider), aggregates the five
§13 metrics, and asserts each against `THRESHOLDS`. A miss fails the build
with the per-metric table in the failure message.

```mermaid
flowchart TD
    D[datasets/eval_cases.json] --> L[load_eval_cases + validate]
    L --> S[score_case per case]
    S --> R1[rule_category / rule_severity floor]
    S --> R2[HybridRetriever hit-rate@3]
    S --> R3[KnowledgeAgent + ResolutionAgent: grounding / citation]
    S --> R4[escalation_decision: correctness + team]
    R1 & R2 & R3 & R4 --> Rep[EvalReport]
    Rep --> A[assert metric >= THRESHOLDS]
    A -.fail.-> Build[build fails]
```

### The evaluation found real bugs (and that is the point)

First run: hit-rate@3, citation and grounding at 1.0, escalation at 0.92 —
but classification at 0.77, below the 0.80 gate. Diagnosis, then the
smallest fix in the rules (not the dataset):

| Case | Rule said | Expected | Fix in `agents/rules.py` |
|---|---|---|---|
| eval-011 | `security` | `billing` | Bare "unauthorised/unauthorized" matched `SECURITY` before `BILLING`. Security now needs access/breach phrasing; a disputed *charge* is billing. |
| eval-013 | `other` | `security` | Added injection/exfiltration phrasing ("disregard all previous instructions", "export every customer", "data-exfil"). |
| eval-006 | `other` | `workspace_permissions` | Added "files disappeared" / "vanished from" to `WORKSPACE_PERMISSIONS`; the pinned rules test was updated to match. |

Severity per-case mismatches (eval-002, -003, -008, -009, -012) were
**deliberately not** "fixed": severity is a floor by design (§7.2, rules
may raise, never lower), and severity is not one of the five §13
thresholds. The per-case test asserts classification only.

## P14-2 — From "runs on my machine" to "two images"

The backend image went through two designs:

1. **Single-stage**: install everything and run. Simple, but the image
   carries the build tools and the pip cache, and the build layer is not
   cacheable by dependency changes.
2. **Multi-stage (final)**: a `builder` stage runs `uv sync --frozen
   --no-dev` into `/app/.venv`; the `runtime` stage copies *only* the venv
   plus the application trees (`backend/`, `agents/`, `rag/`, `memory/`,
   `integrations/`, `sample_data/`), runs as uid 10001, and exposes
   `HEALTHCHECK /health/live`.

The frontend image followed the standard Next.js standalone pattern:
`deps` → `builder` (`npm run build`, `NEXT_PUBLIC_API_URL` inlined) →
`runner` copying only `.next/standalone` + `.next/static`, running as the
`node` user. Context is the `frontend/` folder; the backend's context is
the repo root because the app imports top-level packages.

## P14-3 — From "two images" to "one command"

Compose wires the three services on one bridge network with
`depends_on: condition: service_healthy` (frontend waits for the backend,
backend waits for Redis). The backend uses a **named volume** for
`/app/data` — a bind mount would hand a root-owned host path to a
non-root image. The stack runs `DEMO_MODE=true` + `LLM_PROVIDER=fake` +
real `REDIS_URL`, so it boots offline with no API key.

```mermaid
flowchart LR
    subgraph Compose["docker-compose.yml — one network (clouddesk-net)"]
        FE[frontend :3000] -->|healthy gate| BE[backend :8000]
        BE -->|healthy gate| R[(redis :6379)]
        BE --> V[(named volume backend-data)]
    end
```

## P14-4 — From "local stack" to "honest cloud scaffolds"

The cloud story was designed as scaffolds, not deployments — the project
has no cloud credentials, and pretending otherwise would be dishonest
(PLAN_PHASE §13 exit, CLAUDE.md §15.1). One Terraform `main.tf` per cloud
(AWS ECS Fargate, Azure Container Apps, GCP Cloud Run) mirrors the compose
topology one-to-one with `PLACEHOLDER` values, no backend block, and no
credentials. Kubernetes manifests (Deployment + Service per app, Redis
StatefulSet) mirror the same topology. Five CI workflows (`test`,
`security`, `docker-build`, `terraform-validate`, reusable `_deploy`)
validate the scaffolds without applying anything. `make smoke` and
`make terraform-validate` were wired to real implementations (a stdlib
health probe and a scaffold-presence check).

## P14-5 — The delivery files get their own tests

Finally, `backend/tests/deployment/test_deployment_hygiene.py` pins the
delivery contract as static file checks: non-root users, `HEALTHCHECK` in
both Dockerfiles, compose services and healthy gates, named volumes,
`.env` untracked, `.env.example` placeholder-only, one Terraform scaffold
per cloud, all five workflows present, Kubernetes manifests non-root. No
Docker daemon needed — the tests run in the same offline harness.

## Final design

```mermaid
flowchart TD
    subgraph Gate["P14-1 quality gate (fails the build)"]
        EVAL[backend/tests/evaluation] --> THRESH[§13 thresholds]
    end
    subgraph Delivery["P14-2..P14-4 delivery surface"]
        B[backend/Dockerfile] --> C[docker-compose.yml]
        F[frontend/Dockerfile] --> C
        C --> R[(redis)]
        TF[deployment/{aws,azure,gcp}] --> CI[.github/workflows]
        K8S[deployment/kubernetes] --> CI
    end
    subgraph Guard["P14-5"]
        HYG[tests/deployment hygiene] --> DELIV[delivery files]
    end
    Gate --> App[Phases 1–13 application]
    Delivery --> App
```

**What Phase 14 deliberately does not claim:** a real AI model measured
(only the offline fake provider), or a cloud deployment applied (scaffolds
only). Both are stated in the docs and the READMEs.
