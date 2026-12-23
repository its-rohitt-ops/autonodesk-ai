# CloudDesk — Azure deployment scaffold (P14-4, CLAUDE.md §8 / N8).
#
# SCAFFOLD ONLY: nothing has been applied and no Azure credentials exist in
# this repo. The shape mirrors docker-compose.yml: one Container Apps
# service per app, a Redis cache, and a Postgres Flexible Server standing in
# for the SQLite demo databases in non-demo environments. `terraform
# validate` (via `make terraform-validate`) checks the HCL only.

terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
  # No backend block: local state only for a scaffold. Add an azurerm
  # backend (storage account + container) before any real apply.
}

provider "azurerm" {
  features {}
  # No credentials block: reads from Azure CLI / managed identity.
}

variable "resource_group" {
  description = "Resource group name."
  type        = string
  default     = "clouddesk-rg"
}

variable "location" {
  description = "Azure region."
  type        = string
  default     = "East US"
}

variable "environment" {
  description = "demo, staging, production."
  type        = string
  default     = "demo"
}

variable "backend_image" {
  description = "ACR image URI for the backend (backend/Dockerfile)."
  type        = string
  default     = "PLACEHOLDER.azurecr.io/clouddesk-backend:latest"
}

variable "frontend_image" {
  description = "ACR image URI for the frontend (frontend/Dockerfile)."
  type        = string
  default     = "PLACEHOLDER.azurecr.io/clouddesk-frontend:latest"
}

resource "azurerm_resource_group" "clouddesk" {
  name     = var.resource_group
  location = var.location
  tags = {
    Project     = "clouddesk"
    Environment = var.environment
    ManagedBy   = "terraform"
  }
}

# One Container Apps environment holding both services, mirroring the
# compose network boundary: frontend talks to backend by service name,
# backend talks to Redis by service name.
resource "azurerm_container_app_environment" "clouddesk" {
  name                = "clouddesk-${var.environment}"
  location            = azurerm_resource_group.clouddesk.location
  resource_group_name = azurerm_resource_group.clouddesk.name
  # TODO (real apply): set `default_domain` and the workload profiles for
  # the backend (CPU/memory) and frontend, and wire the Redis + Postgres
  # connections as secret references, never plain variables.
}

output "environment_name" {
  description = "Container Apps environment name (scaffold placeholder)."
  value       = azurerm_container_app_environment.clouddesk.name
}
