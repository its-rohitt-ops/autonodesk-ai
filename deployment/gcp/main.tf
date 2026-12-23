# CloudDesk — GCP deployment scaffold (P14-4, CLAUDE.md §8 / N8).
#
# SCAFFOLD ONLY: nothing has been applied and no GCP credentials exist in
# this repo. The shape mirrors docker-compose.yml: Cloud Run services for
# the backend and frontend, Memorystore Redis, and Cloud SQL Postgres for
# non-demo environments. `terraform validate` (via `make terraform-validate`)
# checks the HCL only.

terraform {
  required_version = ">= 1.5"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
  }
  # No backend block: local state only for a scaffold. Add a GCS backend
  # before any real apply.
}

provider "google" {
  project = var.project_id
  region  = var.region
  # No credentials block: reads from Application Default Credentials.
}

variable "project_id" {
  description = "GCP project ID."
  type        = string
  default     = "PLACEHOLDER-project-id"
}

variable "region" {
  description = "GCP region."
  type        = string
  default     = "us-central1"
}

variable "environment" {
  description = "demo, staging, production."
  type        = string
  default     = "demo"
}

variable "backend_image" {
  description = "Artifact Registry image URI for the backend."
  type        = string
  default     = "PLACEHOLDER-docker.pkg.dev/clouddesk-backend:latest"
}

variable "frontend_image" {
  description = "Artifact Registry image URI for the frontend."
  type        = string
  default     = "PLACEHOLDER-docker.pkg.dev/clouddesk-frontend:latest"
}

resource "google_cloud_run_v2_service" "backend" {
  name     = "clouddesk-backend-${var.environment}"
  location = var.region
  template {
    containers {
      image = var.backend_image
      ports {
        container_port = 8000
      }
      # TODO (real apply): set DATABASE_URL / REDIS_URL / LLM_PROVIDER from
      # Secret Manager, enable the /health/live startup probe, and attach
      # the non-root image. The container must not run as root.
    }
  }
}

resource "google_cloud_run_v2_service" "frontend" {
  name     = "clouddesk-frontend-${var.environment}"
  location = var.region
  template {
    containers {
      image = var.frontend_image
      ports {
        container_port = 3000
      }
      # NEXT_PUBLIC_API_URL is baked in at image build time, not here.
    }
  }
}

output "backend_url" {
  description = "Backend Cloud Run URL (empty until applied)."
  value       = google_cloud_run_v2_service.backend.uri
}
