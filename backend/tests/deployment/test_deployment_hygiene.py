# P14-5 — deployment hygiene. These tests pin the delivery contract in
# TASKS.md / PLAN_PHASE Phase 13: the images, the compose stack, the
# Terraform/CI scaffolds, and the rule that no real secret is ever
# committed. They read files only — no Docker daemon, no network, no cloud
# credentials — so they run in the same offline harness as everything else.
#
# If a check here fails, the delivery file has drifted from the contract;
# fix the file, not the test.

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]  # repo root

BACKEND_DOCKERFILE = ROOT / "backend" / "Dockerfile"
FRONTEND_DOCKERFILE = ROOT / "frontend" / "Dockerfile"
COMPOSE_FILE = ROOT / "docker-compose.yml"
ENV_EXAMPLE = ROOT / ".env.example"
GITIGNORE = ROOT / ".gitignore"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing delivery file: {path.relative_to(ROOT)}"
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Dockerfiles
# ---------------------------------------------------------------------------


class TestDockerfiles:
    @pytest.mark.parametrize("path", [BACKEND_DOCKERFILE, FRONTEND_DOCKERFILE])
    def test_non_root_user(self, path: Path) -> None:
        """Images must run as a non-root user (CLAUDE.md §8)."""
        text = _read(path)
        users = re.findall(r"^USER\s+(\S+)", text, flags=re.MULTILINE)
        assert users, f"{path.name}: no USER instruction"
        assert users[-1] not in {"root", "0"}, f"{path.name}: runs as root"

    @pytest.mark.parametrize("path", [BACKEND_DOCKERFILE, FRONTEND_DOCKERFILE])
    def test_healthcheck_present(self, path: Path) -> None:
        text = _read(path)
        assert re.search(r"^HEALTHCHECK\b", text, flags=re.MULTILINE), (
            f"{path.name}: missing HEALTHCHECK"
        )

    def test_backend_image_exposes_8000_and_runs_uvicorn(self) -> None:
        text = _read(BACKEND_DOCKERFILE)
        assert "EXPOSE 8000" in text
        assert "uvicorn" in text and "backend.app.main:app" in text

    def test_frontend_image_exposes_3000_and_uses_standalone(self) -> None:
        text = _read(FRONTEND_DOCKERFILE)
        assert "EXPOSE 3000" in text
        assert ".next/standalone" in text

    def test_backend_image_uses_uv_lock(self) -> None:
        text = _read(BACKEND_DOCKERFILE)
        assert "uv.lock" in text and "uv sync --frozen" in text

    @pytest.mark.parametrize("path", [ROOT / "backend" / ".dockerignore", ROOT / "frontend" / ".dockerignore"])
    def test_dockerignore_excludes_secrets(self, path: Path) -> None:
        text = _read(path)
        assert re.search(r"^\.env(\.\*)?$", text, flags=re.MULTILINE), (
            f"{path.name}: .env must be excluded from the build context"
        )


# ---------------------------------------------------------------------------
# Compose stack
# ---------------------------------------------------------------------------


class TestComposeStack:
    def test_compose_declares_backend_frontend_and_redis(self) -> None:
        text = _read(COMPOSE_FILE)
        for service in ("backend:", "frontend:", "redis:"):
            assert service in text, f"compose is missing the {service} service"

    def test_compose_backend_uses_demo_mode_and_fake_provider(self) -> None:
        """The local stack must boot offline, like `make backend` (F14)."""
        text = _read(COMPOSE_FILE)
        assert 'DEMO_MODE: "true"' in text or "DEMO_MODE: true" in text
        assert "LLM_PROVIDER: fake" in text

    def test_compose_backend_depends_on_healthy_redis(self) -> None:
        text = _read(COMPOSE_FILE)
        assert "redis:" in text and "condition: service_healthy" in text

    def test_compose_uses_named_volumes_not_host_bind_mounts(self) -> None:
        """A bind mount would hand the non-root image a root-owned path."""
        text = _read(COMPOSE_FILE)
        assert "backend-data:/app/data" in text
        assert "redis-data:/data" in text
        assert not re.search(r"^\s+-\s+\.[^:]*:/app/data", text, flags=re.MULTILINE)

    def test_compose_frontend_build_passes_the_api_url_arg(self) -> None:
        """NEXT_PUBLIC_API_URL is inlined at build time (frontend/lib/api.ts)."""
        text = _read(COMPOSE_FILE)
        assert "NEXT_PUBLIC_API_URL" in text


# ---------------------------------------------------------------------------
# Secrets and .env coverage
# ---------------------------------------------------------------------------


class TestSecretsHygiene:
    def test_no_env_file_is_tracked(self) -> None:
        """Real secrets live in .env, which .gitignore must keep untracked."""
        import subprocess

        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", ".env"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0, ".env is tracked by git"

    def test_gitignore_covers_env_and_runtime_databases(self) -> None:
        text = _read(GITIGNORE)
        assert re.search(r"^\.env$", text, flags=re.MULTILINE)
        assert ".env.*" in text
        assert "!.env.example" in text
        assert "*.db" in text
        assert "node_modules/" in text
        assert ".next/" in text

    def test_env_example_has_only_placeholders(self) -> None:
        """Every value in .env.example must be empty, a known safe default,
        or an obvious placeholder — never a real key or URL."""
        safe_defaults = {
            "true", "false", "fake", "INFO", "info", "development", "local",
            "demo", "memory", "json", "sample_data", "clouddesk-support",
            "clouddesk_knowledge", "sqlite+aiosqlite:///./data/support.db",
            "./data/support.db", "./data/checkpoints.db",
            "http://localhost:3000", "384", "0", "30", "120", "900", "150",
        }
        for line in _read(ENV_EXAMPLE).splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            value = line.split("=", 1)[1].strip()
            assert not value or "PLACEHOLDER" in value or value in safe_defaults, (
                f".env.example leaks a real value: {line}"
            )


# ---------------------------------------------------------------------------
# Deployment scaffolds (P14-4)
# ---------------------------------------------------------------------------


class TestDeploymentScaffolds:
    @pytest.mark.parametrize("cloud", ["aws", "azure", "gcp"])
    def test_each_cloud_has_a_terraform_scaffold(self, cloud: str) -> None:
        text = _read(ROOT / "deployment" / cloud / "main.tf")
        assert "terraform {" in text
        assert "variable " in text
        assert "PLACEHOLDER" in text, f"{cloud}: scaffold must not contain real values"

    @pytest.mark.parametrize(
        "name", ["test.yml", "security.yml", "docker-build.yml", "terraform-validate.yml", "_deploy.yml"]
    )
    def test_ci_workflows_exist(self, name: str) -> None:
        _read(ROOT / ".github" / "workflows" / name)

    def test_kubernetes_manifests_cover_the_stack(self) -> None:
        for name in ("backend.yaml", "frontend.yaml", "redis.yaml"):
            text = _read(ROOT / "deployment" / "kubernetes" / name)
            assert "kind: Deployment" in text or "kind: StatefulSet" in text
            assert "runAsNonRoot: true" in text
