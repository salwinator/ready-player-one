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

# Substrate history: the pipeline was originally built and validated on the
# FLOCI emulator (Phase 0; removed 2026-12-17 — see docs/FLOCI.md). This tree
# now targets REAL AWS ONLY: caller env supplies creds/region, and
# AWS_ENDPOINT_URL stays unset.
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
  # Creds + region resolve from the environment / AWS_PROFILE, NOT hardcoded.
  # The emulator is removed (2026-12-17): this tree targets real AWS only —
  # AWS_PROFILE (or env static keys) + AWS_REGION, AWS_ENDPOINT_URL unset so
  # a stray endpoint cannot silently redirect the provider. terraform
  # validates credentials against real STS.
  skip_metadata_api_check = true # terraform runs off-EC2 (ops host): no instance metadata endpoint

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
