# Backend image — P14-2 (CLAUDE.md §8, N8). Build context is the REPO ROOT:
#   docker build -f backend/Dockerfile -t clouddesk-backend .
# The app imports `agents/`, `rag/`, `memory/` and `integrations/` from the
# repo root (not from a pip-installed package), so the root is the image's
# WORKDIR and those top-level trees are copied in verbatim. `uv` resolves the
# locked dependencies into a venv and only the venv is copied forward, so the
# runtime image carries no uv binary, no pip cache, and no source that the
# build stage used only to install.

# ---- build stage: install the locked dependencies into /app/.venv ---------
FROM python:3.12-slim AS builder
# No interactive prompts during any apt step; never write .pyc files.
ENV PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy
WORKDIR /app
# COPY --from=ghcr.io/astral/uv:0.5 /uv /usr/local/bin/uv

# Install uv without depending on GHCR.
RUN pip install --no-cache-dir uv==0.5.0

# Install dependencies only (no project itself): the lock file plus the
# package metadata are enough, and this layer is cached until deps change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ---- runtime stage: venv + application code, non-root ----------------------
FROM python:3.12-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app
WORKDIR /app
# Only the resolved venv crosses stages.
COPY --from=builder /app/.venv /app/.venv
# Application trees the backend imports at runtime. `src/` holds the
# `autonodesk_ai` console-script package; it is not needed to run uvicorn but
# is tiny and keeps `pip install -e .` parity for the entry point.
COPY backend ./backend
COPY agents ./agents
COPY rag ./rag
COPY memory ./memory
COPY integrations ./integrations
COPY sample_data ./sample_data
COPY src ./src
COPY pyproject.toml uv.lock ./
# Settings default the SQLite databases to ./data/*.db; create it owned by the
# non-root user so a fresh container can write its demo databases without
# root, and bind the working directory to that user.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app
USER appuser
EXPOSE 8000
# Liveness only: readiness (DB/Redis) is exercised by the compose healthcheck
# via /health/ready. python is guaranteed in the slim image; no curl needed.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)" || exit 1
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
