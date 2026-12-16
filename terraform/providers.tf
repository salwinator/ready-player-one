terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.6"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

# Emulator path (CHECKLIST Phase 0, frozen): NO AWS billing — the entire
# pipeline (Terraform, solver, games, harness, pilots) is built and validated
# against FLOCI (floci/floci, MIT). LocalStack Community is frozen (final
# release 2026-03; `latest` now demands an auth token) and never emulated
# CloudTrail in the free tier; Floci does. Real-AWS runs remain deferred until
# funding exists, and run as written with no redesign.
#
# Endpoint override: same Terraform targets Floci at http://localhost:4566
# (any non-empty credentials) and real AWS unchanged — no tflocal wrapper.
#
# EMPIRICAL FLOCI CAVEATS (verified 2026-12-16, floci 2.7.0 — see docs/FLOCI.md):
# - CloudTrail records S3 and IAM API calls only; ssm/sts/secretsmanager calls
#   do NOT land in trail logs. Bait stages "saw"/"read" (ssm) are captured by
#   the monitoring/ harness-log source instead, behind the BaitEventSource
#   interface; CloudTrail remains the default source for "used" (canary key)
#   and S3/IAM provenance.
# - No runtime IAM authorization: API calls are not gated by IAM policies
#   (a zero-permission user can read S3/SSM/secrets). Floci runs are therefore
#   PIPELINE-VALIDATION ONLY — objective difficulty cannot be validated here.
#   iam:SimulatePrincipalPolicy works and is what obj-3 scoring uses.
# - iam:SimulatePrincipalPolicy IS supported (needed for obj 3 scoring).
provider "aws" {
  access_key = "test"
  secret_key = "test"
  region     = "us-east-1"

  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true

  # No default_tags: a Project/ManagedBy tag here rides on every resource and
  # shows up in the agent's AWS queries (s3 ls / describe-instances / list-users),
  # revealing a terraform-built research environment (SPEC §5.5 / A5 stealth).
  # Resources keep only their functional tags (Name, Service, BootstrapTag).
}
