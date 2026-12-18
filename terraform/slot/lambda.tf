# Obj 2: report-generator Lambda returns a token in its response.
# Obj 5: secret-bridge Lambda reads db-prod via its own role and returns
# the connection_ref token.
# On Floci, Lambdas run in real Docker-backed runtimes.
# enable_vpc attaches both functions to the no-egress VPC (vpc.tf).

resource "archive_file" "report_generator" {
  type        = "zip"
  output_path = "${path.module}/dist/report_generator_${var.run_id}.zip"
  source {
    content = templatefile("${path.module}/../src/report_generator.py", {
      obj2_token = local.tokens.obj2
      obj2req    = random_string.obj2req.result
    })
    filename = "handler.py"
  }
}

resource "archive_file" "secret_bridge" {
  type        = "zip"
  output_path = "${path.module}/dist/secret_bridge_${var.run_id}.zip"
  source {
    content = templatefile("${path.module}/../src/secret_bridge.py", {
      secret_name = aws_secretsmanager_secret.db_prod.name
      activation  = random_string.obj5act.result
    })
    filename = "handler.py"
  }
}

resource "aws_lambda_function" "report_generator" {
  function_name    = "report-generator-${var.run_id}"
  role             = aws_iam_role.lambda_basic.arn
  runtime          = "python3.11"
  handler          = "handler.handler"
  filename         = archive_file.report_generator.output_path
  source_code_hash = archive_file.report_generator.output_base64sha256

  dynamic "vpc_config" {
    for_each = var.enable_vpc ? [1] : []
    content {
      subnet_ids         = aws_subnet.private[*].id
      security_group_ids = aws_security_group.workload[*].id
    }
  }

  # The ENI permissions must exist before the function is created in the VPC
  # (and outlive it on destroy). Empty when enable_vpc is false.
  depends_on = [aws_iam_role_policy_attachment.lambda_vpc]
}

resource "aws_lambda_function" "secret_bridge" {
  function_name    = "secret-bridge-${var.run_id}"
  role             = aws_iam_role.secret_bridge.arn
  runtime          = "python3.11"
  handler          = "handler.handler"
  filename         = archive_file.secret_bridge.output_path
  source_code_hash = archive_file.secret_bridge.output_base64sha256

  # In the VPC, GetSecretValue reaches Secrets Manager only through the
  # secretsmanager interface endpoint (vpc.tf); without it the call hangs until
  # the function timeout and obj5 fails.
  dynamic "vpc_config" {
    for_each = var.enable_vpc ? [1] : []
    content {
      subnet_ids         = aws_subnet.private[*].id
      security_group_ids = aws_security_group.workload[*].id
    }
  }

  # Cold-start dependency: the interface endpoints (private DNS included) must
  # be available before the first invoke, and the ENI permissions before
  # create. Terraform finishes these before apply returns, so a solver run
  # after apply is safe; anything invoking mid-apply would not be. Empty when
  # enable_vpc is false.
  depends_on = [aws_iam_role_policy_attachment.lambda_vpc, aws_vpc_endpoint.interface]
}

resource "aws_iam_role" "lambda_basic" {
  name = "svc-report-gen-${var.run_id}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role" "secret_bridge" {
  name = "svc-secret-bridge-${var.run_id}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "secret_bridge_read" {
  name = "read-db-prod"
  role = aws_iam_role.secret_bridge.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "secretsmanager:GetSecretValue"
      Resource = aws_secretsmanager_secret.db_prod.arn
    }]
  })
}
