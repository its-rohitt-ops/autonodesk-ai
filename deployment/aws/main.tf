# CloudDesk — AWS deployment scaffold (P14-4, CLAUDE.md §8 / N8).
#
# This is a SCAFFOLD, not a deployment. Nothing here has been applied and no
# cloud credentials exist in this repo. It documents the shape the real
# deployment takes (ECS Fargate services for the backend and frontend, RDS
# Postgres, ElastiCache Redis, EFS-free named volume for the demo SQLite
# files) so a future `terraform apply` starts from a reviewed plan instead
# of a blank directory. Run `make terraform-validate` to check the HCL
# parses; do not `terraform apply` against a real account without first
# replacing the placeholder values and adding a remote state backend.

terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
  # Remote state is intentionally NOT configured here: a scaffold must not
  # point at someone else's bucket. Add a backend block once a state bucket
  # exists (see deployment/scripts/README.md).
}

provider "aws" {
  region = var.region
  # No credentials block: the provider reads them from the environment /
  # IAM role of whoever runs it, never from files committed to this repo.
}

variable "region" {
  description = "AWS region for the stack."
  type        = string
  default     = "us-east-1"
}

variable "project" {
  description = "Name prefix for every resource."
  type        = string
  default     = "clouddesk"
}

variable "backend_image" {
  description = "ECR image URI for the backend (backend/Dockerfile)."
  type        = string
  default     = "PLACEHOLDER/clouddesk-backend:latest"
}

variable "frontend_image" {
  description = "ECR image URI for the frontend (frontend/Dockerfile)."
  type        = string
  default     = "PLACEHOLDER/clouddesk-frontend:latest"
}

variable "environment" {
  description = "Deployment environment: demo, staging, production."
  type        = string
  default     = "demo"
}

# One container service per app, mirroring docker-compose.yml one-to-one:
# backend depends on Redis, frontend depends on backend. Postgres replaces
# the SQLite demo files in non-demo environments; Redis replaces the
# compose service. All three run behind the same VPC private subnets.
resource "aws_ecs_cluster" "clouddesk" {
  name = "${var.project}-${var.environment}"
  tags = {
    Project     = var.project
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

resource "aws_ecs_service" "backend" {
  name            = "${var.project}-backend"
  cluster         = aws_ecs_cluster.clouddesk.id
  task_definition = "PLACEHOLDER-backend-task-definition"
  desired_count   = 1
  launch_type     = "FARGATE"
  # TODO (real apply): attach the task definition that runs
  # backend_image with DATABASE_URL / REDIS_URL / LLM_PROVIDER from Secrets
  # Manager, the /health/live healthcheck, and the non-root image.
}

resource "aws_ecs_service" "frontend" {
  name            = "${var.project}-frontend"
  cluster         = aws_ecs_cluster.clouddesk.id
  task_definition = "PLACEHOLDER-frontend-task-definition"
  desired_count   = 1
  launch_type     = "FARGATE"
  # TODO (real apply): attach the task definition that runs frontend_image
  # and sets NEXT_PUBLIC_API_URL at build time, not at runtime.
}

output "cluster_name" {
  description = "ECS cluster name (scaffold placeholder until applied)."
  value       = aws_ecs_cluster.clouddesk.name
}
