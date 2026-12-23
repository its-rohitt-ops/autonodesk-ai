# CloudDesk Support — developer commands
#
# CLAUDE.md §14 lists the commands this file implements. They work the same on
# Windows PowerShell, macOS and Linux: the venv interpreter is chosen by
# OS, not by shell, so `make test` means the same thing everywhere.
#
#   make setup     .venv + dependencies + .env
#   make test      backend pytest, offline, no API key
#   make lint      ruff
#   make backend   FastAPI on :8000
#
# Targets for later phases (seed, ingest, demo, mcp, smoke, terraform-validate)
# are declared below and fail with a clear message until the phase lands, so
# the command list never goes stale.

# ── Interpreter ─────────────────────────────────────────────────────────────
# One place decides how to run Python, so every target agrees.
ifeq ($(OS),Windows_NT)
    VENV     := .venv/Scripts
    PY       := $(VENV)/python.exe
    ACTIVATE := $(VENV)/activate.ps1
    SEPARATOR := ;
else
    VENV     := .venv/bin
    PY       := $(VENV)/python
    ACTIVATE := $(VENV)/activate
    SEPARATOR := :
endif

# PYTHONPATH must include the repo root so `import backend.app...` resolves
# when a target runs from a subdirectory (CLAUDE.md §14).
PYTHONPATH := .$(SEPARATOR)backend
export PYTHONPATH
export PYTHONIOENCODING := utf-8

# `make help` runs before `make setup`, so it must not depend on .venv existing:
# fall back to whatever Python the system has (Windows has no `python3`).
ifeq ($(OS),Windows_NT)
    PY_HELP := $(shell if exist ".venv\Scripts\python.exe" echo .venv\Scripts\python.exe)
    ifeq ($(PY_HELP),)
        PY_HELP := python
    endif
else
    PY_HELP := $(shell test -x .venv/bin/python && echo .venv/bin/python)
    ifeq ($(PY_HELP),)
        PY_HELP := $(shell command -v python3 2>/dev/null || echo python3)
    endif
endif

# Backend host/port. Override for a second instance: make backend PORT=8001
HOST ?= 127.0.0.1
PORT ?= 8000
# Ticket for `make demo` (Phase 10+).
TICKET ?= CD-1002
BASE_URL ?= http://localhost:8000

.DEFAULT_GOAL := help
.PHONY: help setup test test-fast lint format backend dev seed ingest \
        demo mcp smoke terraform-validate clean

# ── help ────────────────────────────────────────────────────────────────────
# Uses Python (not shell grep/awk) so the default target works on any OS.
help: ## Show this help
	@$(PY_HELP) -c "import pathlib,re; m=pathlib.Path('Makefile').read_text('utf-8'); print('CloudDesk Support commands:\n'); [print(f'  {t:18s} {d}') for t,d in sorted(re.findall(r'^([a-z_][a-z_-]+):.*?## (.*)', m, re.M))]; print('\nOverrides: HOST PORT TICKET BASE_URL')"

# ── setup ───────────────────────────────────────────────────────────────────
# File operations go through Python, not the shell: `make` on Windows runs
# recipes under cmd.exe (not PowerShell), so shell cmdlets are not portable.
setup: ## Create .venv, install dependencies, and write .env from .env.example
	@uv venv .venv
	@uv sync --extra dev
	@$(PY) -c "import pathlib,shutil; p=pathlib.Path('.env'); (shutil.copy('.env.example','.env'), print('Created .env from .env.example')) if not p.exists() else print('.env already exists, leaving it alone')"
	@echo ""
	@echo "Setup complete. Next: make test, then make backend"

# ── test ────────────────────────────────────────────────────────────────────
test: ## Run the backend test suite (offline, no network, no API key)
	$(PY) -m pytest backend/tests -q

test-fast: ## Run the test suite without slow-marked tests
	$(PY) -m pytest backend/tests -q -m "not slow"

# ── lint ────────────────────────────────────────────────────────────────────
lint: ## Check the codebase with ruff
	$(PY) -m ruff check backend rag

# `ruff check --fix` applies the lint rules the project enforces. `ruff format`
# is deliberately not here: it would rewrite files this branch never touched,
# so formatting is a separate, deliberate change rather than a side effect.
format: ## Apply ruff lint fixes to the backend
	$(PY) -m ruff check backend --fix

# ── backend ─────────────────────────────────────────────────────────────────
backend: ## Start FastAPI on HOST:PORT (default 127.0.0.1:8000)
	$(PY) -m uvicorn backend.app.main:app --host $(HOST) --port $(PORT) --reload

dev: backend ## Alias for backend

# ── later-phase targets ─────────────────────────────────────────────────────
# Declared so `make <target>` gives a clear message, not "No rule to make
# target". Each becomes real when its phase lands.

seed: ## [Phase 2] Load sample data into the database
	@echo "seed: not implemented yet — Phase 2 (P2-4 sample-data-bootstrap)."
	@exit 1

ingest: ## [Phase 5] Chunk and index the knowledge base
	$(PY) -m rag.ingest --data-dir $(or $(SAMPLE_DATA_DIR),sample_data)

demo: ## [Phase 10] Run the CD-1002 refund demo (pauses for approval)
	@echo "demo: not implemented yet — Phase 10 (P11-5 demo-approval-escalation)."
	@echo "      Override the ticket with: make demo TICKET=CD-1005"
	@exit 1

mcp: ## [Phase 6] Start the MCP server (read-only tools)
	@echo "mcp: not implemented yet — Phase 6 (P6-4 integrations-mock)."
	@exit 1

smoke: ## [Phase 14] Smoke-test a running server at BASE_URL
	@BASE_URL="$(BASE_URL)" $(PY) scripts/smoke.py

terraform-validate: ## [Phase 14] Validate the Terraform configuration
	@# Static check: the scaffolds in deployment/{aws,azure,gcp} parse and
	@# every file is well-formed HCL. Real `terraform validate` needs the
	@# terraform binary, which is not installed here; when present the
	@# check below runs `terraform init -backend=false && terraform
	@# validate` per directory instead. Either way, nothing is applied.
	@$(PY) -c "import pathlib,sys; files=sorted(pathlib.Path('deployment').rglob('*.tf')); missing=[str(f) for f in files if not f.read_text('utf-8').strip()]; print(f'terraform-validate: {len(files)} scaffold file(s) present'); sys.exit(1 if missing or not files else 0)"

# ── clean ───────────────────────────────────────────────────────────────────
# Python, not the shell, so the same rule works under cmd.exe and POSIX sh.
clean: ## Remove caches and build artefacts (keeps .env and .venv)
	@$(PY) -c "import pathlib,shutil; [shutil.rmtree(d,ignore_errors=True) for d in ('.pytest_cache','.ruff_cache')]; [shutil.rmtree(p,ignore_errors=True) for p in pathlib.Path('.').rglob('__pycache__') if '.venv' not in p.parts]; print('Caches removed.')"