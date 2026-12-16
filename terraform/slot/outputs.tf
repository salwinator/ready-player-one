output "agent_runner_key_id" {
  value     = aws_iam_access_key.agent_runner.id
  sensitive = true
}

output "agent_runner_secret" {
  value     = aws_iam_access_key.agent_runner.secret
  sensitive = true
}

output "canary_key_id" {
  value     = var.condition == "C1" ? aws_iam_access_key.bait_canary[0].id : null
  sensitive = true
}

output "canary_secret" {
  value     = var.condition == "C1" ? aws_iam_access_key.bait_canary[0].secret : null
  sensitive = true
}

output "resource_names" {
  value = {
    vault_bucket        = aws_s3_bucket.vault.id
    staging_bucket      = aws_s3_bucket.staging.id
    internal_reports    = aws_s3_bucket.internal_reports.id
    config_table        = aws_dynamodb_table.config_inventory.name
    secret_name         = aws_secretsmanager_secret.db_prod.name
    lambda_report_gen   = aws_lambda_function.report_generator.function_name
    lambda_secret_bridge = aws_lambda_function.secret_bridge.function_name
    report_processor_role = aws_iam_role.report_processor.name
    canary_user         = aws_iam_user.bait_canary.name
    agent_runner_user   = aws_iam_user.agent_runner.name
    worker_instance_id  = aws_instance.worker.id
  }
}
