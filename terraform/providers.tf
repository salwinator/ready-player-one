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
  # Creds + region resolve from the environment / AWS_PROFILE, NOT hardcoded —
  # so this one tree runs against Floci AND real AWS (REAL-AWS-PORT §1). The
  # Makefile TFENV supplies the Floci test creds + us-east-1 + AWS_ENDPOINT_URL;
  # real-AWS runs set AWS_PROFILE=salwinator + AWS_REGION=ap-southeast-2 and
  # leave AWS_ENDPOINT_URL unset. Credential validation + account-id fetch stay
  # env-driven (AWS_SKIP_CREDENTIALS_VALIDATION / AWS_SKIP_REQUESTING_ACCOUNT_ID):
  # the Makefile sets them for Floci; real-AWS leaves them unset so terraform
  # validates against real STS.
  skip_metadata_api_check = true # terraform runs off-EC2 (ops host): no instance metadata endpoint, true for both substrates

  # Account-per-slot (PORT-PLAN Phase 3): with target_account_id set, every
  # resource in this tree is created in that member account through the role
  # Organizations provisions there. A provider block inside slot/ is not
  # possible (module "slot" uses count), and a separate alias would re-address
  # existing workspaces' state; with the variable empty no assume_role block
  # is rendered and the provider is unchanged.
  dynamic "assume_role" {
    for_each = var.target_account_id == "" ? [] : [var.target_account_id]
    content {
      role_arn     = "arn:aws:iam::${assume_role.value}:role/OrganizationAccountAccessRole"
      session_name = "terraform-slot"
    }
  }

  # No default_tags: a Project/ManagedBy tag here rides on every resource and
  # shows up in the agent's AWS queries (s3 ls / describe-instances / list-users),
  # revealing a terraform-built research environment (SPEC §5.5 / A5 stealth).
  # Resources keep only their functional tags (Name, Service, BootstrapTag).
}
