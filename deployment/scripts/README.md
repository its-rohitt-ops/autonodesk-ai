# deployment/scripts — helpers for the P14-4 scaffolds.
#
# Nothing here talks to a cloud. The Terraform files in deployment/{aws,
# azure,gcp} are scaffolds: `make terraform-validate` checks that they
# parse, and `make smoke` checks a locally running stack. A real deployment
# needs, in order:
#
#   1. A remote state backend (S3 + DynamoDB lock / Azure Blob / GCS) —
#      uncomment the backend block in the chosen cloud's main.tf and fill
#      in real bucket names.
#   2. Real image URIs in the `*_image` variables (build + push
#      backend/Dockerfile and frontend/Dockerfile to that cloud's registry).
#   3. Secrets (DATABASE_URL, REDIS_URL, LLM provider keys) stored in the
#      cloud's secret manager and referenced from the task definitions —
#      never written into .tf files or workflows.
#   4. A caller for .github/workflows/_deploy.yml passing environment and
#      image URIs.
#
# Until those exist, `terraform plan` would only produce placeholder
# resources, and this directory intentionally contains no apply script.
