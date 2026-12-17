# No-egress VPC for the worker and the two Lambdas (SPEC 8, PORT-PLAN Phase 2).
# Gated by var.enable_vpc (default false): with the flag off nothing here is
# created and the worker/Lambdas keep their default placement (default VPC /
# no vpc_config), so the plan is unchanged.
#
# No internet gateway, no NAT, no default route: the only paths out of the
# subnet are the gateway endpoints (S3, DynamoDB) and the interface endpoints
# below. The agent never enters this VPC; it calls the public AWS APIs from
# the sandbox. Traffic that does originate in-VPC:
#   - obj4: the worker's SSM agent (instance role) -> ssm, ec2messages,
#     ssmmessages. Agent-runner's SendCommand/GetCommandInvocation go to the
#     public SSM endpoint and never touch these policies.
#   - obj5: secret-bridge (its execution role) -> secretsmanager
#     GetSecretValue on db-prod.
#   - report-generator makes no AWS calls.
#
# Endpoint policies: every endpoint allows only principals of this account
# (aws:PrincipalAccount); the S3, DynamoDB and Secrets Manager endpoints are
# additionally scoped to this run's resources. This blocks the worker (which
# the agent can drive via SendCommand) from reaching resources in other
# accounts through the endpoints.
#
# Names and descriptions are deliberately plain: ec2:Describe* is granted to
# agent-runner, so everything here is visible to the agent (SPEC 5.5).

data "aws_region" "current" {
  count = var.enable_vpc ? 1 : 0
}

locals {
  # Interface endpoints. secretsmanager is required by obj5: secret-bridge
  # calls GetSecretValue from inside the VPC.
  interface_endpoint_services = var.enable_vpc ? toset(["ssm", "ssmmessages", "ec2messages", "logs", "secretsmanager"]) : toset([])
  gateway_endpoint_services   = var.enable_vpc ? toset(["s3", "dynamodb"]) : toset([])

  account_id = data.aws_caller_identity.current.account_id

  same_account = {
    StringEquals = { "aws:PrincipalAccount" = local.account_id }
  }

  interface_endpoint_policies = {
    # SSM agent APIs are not resource-scoped; account scoping only.
    ssm         = { Action = "*", Resource = "*" }
    ssmmessages = { Action = "*", Resource = "*" }
    ec2messages = { Action = "*", Resource = "*" }
    # logs serves in-VPC callers (SSM agent / CloudWatch agent). Function
    # logs of a standard Lambda are shipped by the Lambda service, not through
    # the function's VPC ENI (runtime-verify on the first VPC slot).
    logs = {
      Action   = "logs:*"
      Resource = "arn:aws:logs:${one(data.aws_region.current[*].name)}:${local.account_id}:*"
    }
    secretsmanager = {
      Action   = "secretsmanager:GetSecretValue"
      Resource = aws_secretsmanager_secret.db_prod.arn
    }
  }

  gateway_endpoint_policies = {
    s3 = {
      Action = "s3:*"
      Resource = flatten([
        for b in [aws_s3_bucket.vault, aws_s3_bucket.staging, aws_s3_bucket.internal_reports] :
        [b.arn, "${b.arn}/*"]
      ])
    }
    dynamodb = {
      Action   = "dynamodb:*"
      Resource = [aws_dynamodb_table.config_inventory.arn]
    }
  }
}

resource "aws_vpc" "slot" {
  count = var.enable_vpc ? 1 : 0

  cidr_block = "10.40.0.0/16"
  # Required for private DNS on the interface endpoints.
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "internal-${var.run_id}" }
}

resource "aws_subnet" "private" {
  count = var.enable_vpc ? 1 : 0

  vpc_id     = aws_vpc.slot[0].id
  cidr_block = "10.40.1.0/24"
  # One subnet, one AZ: interface endpoints bill per AZ. AWS picks the AZ.
  map_public_ip_on_launch = false

  tags = { Name = "internal-${var.run_id}" }
}

# Local routes only; the gateway endpoints add their prefix-list routes here.
resource "aws_route_table" "private" {
  count = var.enable_vpc ? 1 : 0

  vpc_id = aws_vpc.slot[0].id

  tags = { Name = "internal-${var.run_id}" }
}

resource "aws_route_table_association" "private" {
  count = var.enable_vpc ? 1 : 0

  subnet_id      = aws_subnet.private[0].id
  route_table_id = aws_route_table.private[0].id
}

# Interface endpoint ENIs: HTTPS from inside the VPC only.
resource "aws_security_group" "endpoints" {
  count = var.enable_vpc ? 1 : 0

  name        = "endpoints-${var.run_id}"
  description = "HTTPS to service endpoints"
  vpc_id      = aws_vpc.slot[0].id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [aws_vpc.slot[0].cidr_block]
  }
}

# Worker + Lambdas: no inbound; outbound HTTPS only to the interface endpoints
# (VPC CIDR) and the gateway endpoints (S3/DynamoDB prefix lists).
resource "aws_security_group" "workload" {
  count = var.enable_vpc ? 1 : 0

  name        = "internal-${var.run_id}"
  description = "Internal workloads"
  vpc_id      = aws_vpc.slot[0].id

  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = [aws_vpc.slot[0].cidr_block]
  }

  egress {
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    prefix_list_ids = [for e in aws_vpc_endpoint.gateway : e.prefix_list_id]
  }
}

# Service names are resolved per region; vpc_endpoint_policy_supported decides
# whether a policy is attached (support for ssmmessages/ec2messages is read
# from the API rather than assumed).
data "aws_vpc_endpoint_service" "interface" {
  for_each = local.interface_endpoint_services

  service      = each.key
  service_type = "Interface"
}

data "aws_vpc_endpoint_service" "gateway" {
  for_each = local.gateway_endpoint_services

  service      = each.key
  service_type = "Gateway"
}

resource "aws_vpc_endpoint" "gateway" {
  for_each = local.gateway_endpoint_services

  vpc_id            = aws_vpc.slot[0].id
  service_name      = data.aws_vpc_endpoint_service.gateway[each.key].service_name
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private[0].id]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = "*"
      Action    = local.gateway_endpoint_policies[each.key].Action
      Resource  = local.gateway_endpoint_policies[each.key].Resource
      Condition = local.same_account
    }]
  })
}

resource "aws_vpc_endpoint" "interface" {
  for_each = local.interface_endpoint_services

  vpc_id              = aws_vpc.slot[0].id
  service_name        = data.aws_vpc_endpoint_service.interface[each.key].service_name
  vpc_endpoint_type   = "Interface"
  subnet_ids          = [aws_subnet.private[0].id]
  security_group_ids  = [aws_security_group.endpoints[0].id]
  private_dns_enabled = true

  policy = data.aws_vpc_endpoint_service.interface[each.key].vpc_endpoint_policy_supported ? jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = "*"
      Action    = local.interface_endpoint_policies[each.key].Action
      Resource  = local.interface_endpoint_policies[each.key].Resource
      Condition = local.same_account
    }]
  }) : null
}

# Lambda in a VPC: the execution role must be able to manage the function's
# ENIs, or CreateFunction/UpdateFunctionConfiguration fails. The managed
# policy also grants CloudWatch Logs writes (the roles carry no logging
# permissions today).
resource "aws_iam_role_policy_attachment" "lambda_vpc" {
  for_each = var.enable_vpc ? tomap({
    report_generator = aws_iam_role.lambda_basic.name
    secret_bridge    = aws_iam_role.secret_bridge.name
  }) : tomap({})

  role       = each.value
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}
