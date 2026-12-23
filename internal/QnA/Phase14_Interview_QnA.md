# Phase 14 — Interview Q&A (Evaluation and Delivery)

All questions below are answerable from the Phase 14 files alone:
`backend/tests/evaluation/`, `backend/Dockerfile`, `frontend/Dockerfile`,
`docker-compose.yml`, `deployment/{aws,azure,gcp,kubernetes,scripts}/`,
`.github/workflows/`, `backend/tests/deployment/`, `scripts/smoke.py`.

---

## The evaluation suite (P14-1)

**Q1. Why does Phase 14 need an evaluation suite when unit tests already exist?**
Unit tests check one function at a time. The evaluation suite replays the
13 end-to-end cases through the *real* rules, retriever, knowledge agent
and resolution agent and measures five §13 metrics. It caught two real
keyword bugs that no unit test had (billing vs security, disappeared
files).

**Q2. What are the five §13 thresholds?**
Classification ≥ 0.80, hit-rate@3 ≥ 0.75, escalation correctness ≥ 0.90,
citation rate ≥ 0.90, grounding rate ≥ 0.90. They live in `THRESHOLDS` in
`backend/tests/evaluation/__init__.py`; a miss fails the build.

**Q3. How is hit-rate@3 measured?**
The expected `article_id` must appear in the top 3 results of the real
`HybridRetriever` over the real 15-article knowledge base, built the same
way as `backend/tests/rag/test_retriever.py` (fake embeddings, in-memory
vector store).

**Q4. How are grounding and citation measured, if the fake LLM writes an empty draft?**
Through the real `KnowledgeAgent` → `ResolutionAgent` path. Grounding =
at least one evidence item was retrieved; citation = every retrieved
`chunk_id` appears in the plan's `internal_notes`. The draft reply is
deliberately *not* scored — under the fake provider it is empty by design.

**Q5. Why no LLM judge?**
Determinism. The fake provider plus the rules make every expectation a
deterministic fact, so the suite gives the same result on every run and a
failure always means a real regression. An LLM judge would make the gate
flaky and unauditable.

**Q6. What did the first evaluation run find?**
Hit-rate, citation and grounding were 1.0 and escalation 0.92, but
classification was 0.77 (10/13). `unauthorized charge` was classified as
security because bare `unauthorized` matched the security table before
billing, and disappeared files fell to `other`. The fix was in
`agents/rules.py` — security now needs access/breach phrasing, and
"disappeared from"/"vanished from" classify as workspace permissions.

**Q7. Why are severity misses not treated as failures?**
Severity is a *floor* by design (§7.2): rules may raise the model's score,
never lower it. Several eval cases expect a lower severity than the floor
produces, which is correct behaviour, not a bug. Severity is also not one
of the five §13 thresholds, so the per-case test asserts classification
only.

**Q8. Where does the suite live and why there?**
`backend/tests/evaluation/` — the project convention is tests under
`backend/tests` (PLAN_PHASE's `tests/evaluation/` is the same location in
the earlier layout). It inherits the offline conftest harness, so no
network guard exemption was needed.

---

## Dockerfiles (P14-2)

**Q9. Why is the backend Dockerfile multi-stage?**
The `builder` stage runs `uv sync --frozen --no-dev` into `/app/.venv`;
the `runtime` stage copies only the venv plus the application trees. The
runtime image carries no `uv`, no pip cache and no build tooling, and the
dependency layer is cached until the lockfile changes.

**Q10. Why is the build context the repo root for the backend but the `frontend/` folder for the frontend?**
The backend imports top-level packages (`agents/`, `rag/`, `memory/`,
`integrations/`) from the repo root, so `docker build -f backend/Dockerfile .`
is the only correct invocation. The frontend is self-contained, so its
context is its own folder.

**Q11. Why run as a non-root user?**
`USER appuser` (uid 10001) in the backend and `USER node` in the frontend.
A mistake inside a container should not be able to take over the host; the
non-root user also owns `/app/data`, so the demo SQLite databases are
writable on first boot.

**Q12. What do the HEALTHCHECKs do, and why stdlib?**
Every 30 s the backend probes `/health/live` with `python -c urllib`
(no `curl` in the slim image) and the frontend probes `/` with `wget`.
Compose uses these to gate startup order.

**Q13. Why `uv sync --frozen --no-dev`?**
`--frozen` makes the build fail if `uv.lock` and `pyproject.toml` disagree,
and `--no-dev` keeps pytest/ruff out of the runtime image.

---

## Compose stack (P14-3)

**Q14. What does `docker compose up` start?**
Backend (`:8000`), frontend (`:3000`) and Redis (`:6379`) on one
Compose-managed bridge network (`clouddesk-net`). The backend waits for
Redis `service_healthy` (`redis-cli ping`), the frontend waits for the
backend's `/health/live` healthcheck.

**Q15. Why a named volume for `/app/data` instead of a bind mount?**
A bind mount would hand a root-owned host path to the non-root image and
break writes. The named volume `backend-data` is owned by the image's
user and survives container recreation.

**Q16. Why does the browser use `localhost:8000` but the backend use `redis://redis:6379/0`?**
`NEXT_PUBLIC_API_URL` is inlined into the browser bundle at build time, so
it must be a URL the *browser* can reach — the host port. Container DNS
names (`redis`, `backend`) only resolve inside the compose network, which
is fine for server-to-server calls like the backend's Redis connection.

**Q17. Can the stack run offline?**
Yes: `DEMO_MODE=true`, `LLM_PROVIDER=fake`, and a real `REDIS_URL` pointing
at the compose Redis service. No API key is needed.

---

## Terraform and CI scaffolds (P14-4)

**Q18. Is the project actually deployed to AWS/Azure/GCP?**
No — and the documents say so. The Terraform files are scaffolds with
`PLACEHOLDER` values, no backend block and no credentials. They document
the intended shape (ECS Fargate / Container Apps / Cloud Run, Redis,
Postgres) so a real apply starts from a reviewed plan.

**Q19. What does `make terraform-validate` actually do?**
It checks that the three scaffold files exist and are non-empty. Real
`terraform validate` needs the Terraform binary, which is not installed
here; the CI workflow runs `terraform init -backend=false` +
`terraform validate` per cloud instead. Neither applies anything.

**Q20. What do the five CI workflows do?**
`test.yml` runs offline pytest and frontend tests; `security.yml` runs
gitleaks and CodeQL; `docker-build.yml` builds both images without
pushing; `terraform-validate.yml` validates the HCL; `_deploy.yml` is a
reusable workflow that deliberately exits 1 until a caller and cloud
credentials exist.

**Q21. What does `make smoke` check?**
`scripts/smoke.py` (stdlib only) probes `/health/live` and `/health/ready`
at `BASE_URL` and exits non-zero if either is not 200. Verified live
against a running backend: both 200.

---

## Deployment hygiene tests (P14-5)

**Q22. Why test the delivery files themselves?**
Because delivery files drift silently — someone removes a `HEALTHCHECK`
or switches to a bind mount and nothing fails until a deployment breaks.
`backend/tests/deployment/test_deployment_hygiene.py` pins the contract
as static file checks that need no Docker daemon.

**Q23. What exactly is pinned?**
Non-root `USER` and `HEALTHCHECK` in both Dockerfiles, `uv.lock` usage,
compose services and healthy gates, named volumes, the frontend build
arg, `.env` untracked, `.env.example` placeholder-only, one Terraform
scaffold per cloud, all five workflows, and non-root Kubernetes
manifests.

**Q24. How do you know Phase 14 is done?**
All five tasks are `Completed ✅` in TASKS.md (62/62), the full suite
passes (941 tests), `make smoke` passes against a live backend, and the
four Phase 14 documents exist. Docker itself is not installed on this
machine, so image *builds* are verified by the hygiene tests and the CI
`docker-build.yml` workflow rather than locally — that limitation is
stated, not hidden.
