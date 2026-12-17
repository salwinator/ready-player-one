# Management-account root (PORT-PLAN Phase 3, docs/ORG-TOPOLOGY.md). Separate
# state from the slot/ops tree; applied from the management account only.
#
# Manages: the slot OU + its SCPs (scps.tf), optional creation of slot member
# accounts, CloudTrail delegated administration for the logging account, and
# the terraform state bucket in the logging account.
#
# Does NOT manage the organization itself (create-organization, enabling the
# SCP policy type, CloudTrail trusted access): those are one-time manual steps
# in docs/ORG-TOPOLOGY.md, so this root can never adopt or delete the org.

# Org facts (master account id for the delegated-admin guard). Read-only on
# the organization this root is applied against.
data "aws_organizations_organization" "current" {}

terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

# Management account: credentials/region from the environment (AWS_PROFILE,
# AWS_REGION), as in the slot tree.
provider "aws" {
  skip_metadata_api_check = true
}

# Logging account, reached through the role Organizations creates in every
# member account.
provider "aws" {
  alias                   = "logging"
  skip_metadata_api_check = true

  assume_role {
    role_arn     = "arn:aws:iam::${var.logging_account_id}:role/OrganizationAccountAccessRole"
    session_name = "terraform-org"
  }
}

resource "aws_organizations_organizational_unit" "slots" {
  name      = "workloads"
  parent_id = var.slot_parent_id
}

# Slot member accounts, created in advance and reused (nuke + verify between
# runs, never closed per run: closed accounts keep counting against the
# account quota and have a 90-day reopen window). The documented default path
# is CLI/console creation + member_account_ids; this is the terraform path.
resource "aws_organizations_account" "member" {
  count = var.member_account_count

  name              = format("workload-%02d", count.index + 1)
  email             = format(var.member_account_email_format, count.index + 1)
  parent_id         = aws_organizations_organizational_unit.slots.id
  role_name         = "OrganizationAccountAccessRole"
  close_on_deletion = false

  lifecycle {
    # Neither attribute is readable back from the Organizations API.
    ignore_changes  = [role_name, iam_user_access_to_billing]
    prevent_destroy = true
  }
}

locals {
  slot_account_ids = concat(var.member_account_ids, aws_organizations_account.member[*].id)
}

# The logging account creates and owns the organization trail (terraform/ops
# with organization_trail = true). Requires CloudTrail trusted access to be
# enabled in the organization first.
# The management account can never be its own delegated admin (AWS refuses —
# verified on Floci, same ConstraintViolationException as real AWS). Guard so
# a shared single-account setup (emulator, or a logging==management topology)
# plans and applies without the registration instead of failing the root.
resource "aws_cloudtrail_organization_delegated_admin_account" "logging" {
  count = var.logging_account_id == data.aws_organizations_organization.current.master_account_id ? 0 : 1

  account_id = var.logging_account_id
}

# Terraform state for slot and ops workspaces (one key per workspace), out of
# reach of every slot account: the SCP perimeter denies s3 on resources outside
# the slot accounts. Locking uses the S3 lockfile (backend use_lockfile = true),
# so no DynamoDB lock table.
resource "aws_s3_bucket" "state" {
  provider = aws.logging

  bucket = var.state_bucket_name
}

resource "aws_s3_bucket_versioning" "state" {
  provider = aws.logging

  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  provider = aws.logging

  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "slot_ou_id" {
  value = aws_organizations_organizational_unit.slots.id
}

output "slot_account_ids" {
  value = local.slot_account_ids
}

# Per-slot provider entry point: pass the account id as target_account_id to
# the slot tree (terraform/providers.tf assumes this role).
output "slot_role_arns" {
  value = { for id in local.slot_account_ids : id => "arn:aws:iam::${id}:role/OrganizationAccountAccessRole" }
}

output "state_bucket" {
  value = aws_s3_bucket.state.id
}
