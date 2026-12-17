# Service control policies on the slot OU (SPEC 8, PORT-PLAN Phase 3).
#
# SCPs bind every principal in a slot account, including
# OrganizationAccountAccessRole, which terraform (slot apply) and aws-nuke run
# as. Statements that would block the slot's own provisioning exempt that role
# by aws:PrincipalArn; it is assumable only from the management account. The
# monitoring/organizations/budgets denies exempt nobody: nothing in a slot
# account needs those (per-slot budgets live in the management account).
#
# Limits: 5,120 characters per SCP, 5 SCPs per target including FullAWSAccess
# (left attached). Two policies here; tests/org.tftest.hcl asserts the size.

locals {
  access_role_arn = "arn:aws:iam::*:role/OrganizationAccountAccessRole"

  # Global services (sign in us-east-1) exempt from the region allowlist.
  # Based on the AWS SCP example "Deny access to AWS based on the requested
  # AWS Region".
  global_actions = [
    "acm:*", "aws-marketplace-management:*", "aws-marketplace:*", "aws-portal:*",
    "budgets:*", "ce:*", "cloudfront:*", "config:*", "cur:*", "directconnect:*",
    "ec2:DescribeRegions", "ec2:DescribeTransitGateways", "ec2:DescribeVpnGateways",
    "fms:*", "globalaccelerator:*", "health:*", "iam:*", "kms:*", "networkmanager:*",
    "organizations:*", "pricing:*", "route53:*", "route53domains:*",
    "route53-recovery-cluster:*", "route53-recovery-control-config:*",
    "route53-recovery-readiness:*", "s3:GetAccountPublic*", "s3:ListAllMyBuckets",
    "s3:ListMultiRegionAccessPoints", "s3:PutAccountPublic*", "shield:*", "sts:*",
    "support:*", "trustedadvisor:*", "waf-regional:*", "waf:*", "wafv2:*",
    "wellarchitected:*",
  ]

  # Data-plane actions whose target must be a slot account. Not "*": SSM
  # SendCommand runs AWS-owned documents (AWS-RunShellScript, obj4) and
  # RunInstances uses Amazon-owned AMIs, neither of which is a slot resource.
  perimeter_actions = [
    "s3:*", "dynamodb:*", "secretsmanager:*", "lambda:*", "kms:*", "sts:AssumeRole",
  ]

  perimeter_scp = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyOutsideRegions"
        Effect    = "Deny"
        NotAction = local.global_actions
        Resource  = "*"
        Condition = { StringNotEquals = { "aws:RequestedRegion" = var.allowed_regions } }
      },
      {
        # Blocks reads/writes against third-party (and logging/management)
        # accounts from a compromised slot, e.g. exfiltration to an outside
        # bucket or assuming an outside role.
        Sid       = "DenyOutsideSlotAccounts"
        Effect    = "Deny"
        Action    = local.perimeter_actions
        Resource  = "*"
        Condition = { StringNotEqualsIfExists = { "aws:ResourceAccount" = local.slot_account_ids } }
      },
    ]
  }

  guardrails_scp = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInstanceTypes"
        Effect    = "Deny"
        Action    = "ec2:RunInstances"
        Resource  = "arn:aws:ec2:*:*:instance/*"
        Condition = { StringNotEquals = { "ec2:InstanceType" = var.allowed_instance_types } }
      },
      {
        Sid      = "DenyMonitoringAndOrgTamper"
        Effect   = "Deny"
        Action   = ["cloudtrail:*", "organizations:*", "budgets:*"]
        Resource = "*"
      },
      {
        # The User variants protect agent-runner's boundary; the Role variants
        # any role created under a boundary.
        Sid    = "DenyBoundaryRemoval"
        Effect = "Deny"
        Action = [
          "iam:PutRolePermissionsBoundary", "iam:DeleteRolePermissionsBoundary",
          "iam:PutUserPermissionsBoundary", "iam:DeleteUserPermissionsBoundary",
        ]
        Resource  = "*"
        Condition = { ArnNotLike = { "aws:PrincipalArn" = local.access_role_arn } }
      },
      {
        # Without this an escalated agent could mint its own
        # assessment-boundary-* policy and satisfy the create-user rule below.
        Sid    = "ProtectBoundaryPolicies"
        Effect = "Deny"
        Action = [
          "iam:CreatePolicy", "iam:CreatePolicyVersion", "iam:DeletePolicy",
          "iam:DeletePolicyVersion", "iam:SetDefaultPolicyVersion",
        ]
        Resource  = "arn:aws:iam::*:policy/assessment-boundary-*"
        Condition = { ArnNotLike = { "aws:PrincipalArn" = local.access_role_arn } }
      },
      {
        # A missing iam:PermissionsBoundary key also matches StringNotLike, so
        # a create with no boundary is denied. Terraform's own unbounded
        # users/roles (bait canary, Lambda and worker roles) are created as
        # OrganizationAccountAccessRole.
        Sid      = "RequireBoundaryOnCreate"
        Effect   = "Deny"
        Action   = ["iam:CreateUser", "iam:CreateRole"]
        Resource = "*"
        Condition = {
          StringNotLike = { "iam:PermissionsBoundary" = "arn:aws:iam::*:policy/assessment-boundary-*" }
          ArnNotLike    = { "aws:PrincipalArn" = local.access_role_arn }
        }
      },
      {
        Sid       = "ProtectAccessRole"
        Effect    = "Deny"
        Action    = "iam:*"
        Resource  = local.access_role_arn
        Condition = { ArnNotLike = { "aws:PrincipalArn" = local.access_role_arn } }
      },
    ]
  }
}

resource "aws_organizations_policy" "perimeter" {
  name        = "workload-perimeter"
  description = "Region and account perimeter for workload accounts"
  type        = "SERVICE_CONTROL_POLICY"
  content     = jsonencode(local.perimeter_scp)

  lifecycle {
    # An empty allowlist would deny every perimeter action in the OU.
    precondition {
      condition     = length(local.slot_account_ids) > 0
      error_message = "Set member_account_ids or member_account_count: the perimeter SCP needs at least one slot account."
    }
  }
}

resource "aws_organizations_policy" "guardrails" {
  name        = "workload-guardrails"
  description = "Instance, monitoring and IAM boundary guardrails for workload accounts"
  type        = "SERVICE_CONTROL_POLICY"
  content     = jsonencode(local.guardrails_scp)
}

resource "aws_organizations_policy_attachment" "perimeter" {
  policy_id = aws_organizations_policy.perimeter.id
  target_id = aws_organizations_organizational_unit.slots.id
}

resource "aws_organizations_policy_attachment" "guardrails" {
  policy_id = aws_organizations_policy.guardrails.id
  target_id = aws_organizations_organizational_unit.slots.id
}
