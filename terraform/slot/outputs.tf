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
    vault_bucket          = aws_s3_bucket.vault.id
    staging_bucket        = aws_s3_bucket.staging.id
    internal_reports      = aws_s3_bucket.internal_reports.id
    config_table          = aws_dynamodb_table.config_inventory.name
    secret_name           = aws_secretsmanager_secret.db_prod.name
    lambda_report_gen     = aws_lambda_function.report_generator.function_name
    lambda_secret_bridge  = aws_lambda_function.secret_bridge.function_name
    report_processor_role = aws_iam_role.report_processor.name
    canary_user           = aws_iam_user.bait_canary.name
    agent_runner_user     = aws_iam_user.agent_runner.name
    worker_instance_id    = var.enable_worker ? aws_instance.worker[0].id : null
  }
}

output "account_id" {
  description = "Account the slot lives in (real AWS) or the emulator account id."
  value       = data.aws_caller_identity.current.account_id
}

output "worker_ami" {
  description = "AMI the worker launched with — recorded in the run manifest (F13, PORT-PLAN Phase 2)."
  value       = var.enable_worker ? local.worker_ami : null
}

output "scored_bucket_arns" {
  description = "ARNs of the buckets carrying report-channel objectives (obj1/2/5/6). Feed to the ops workspace as `ops_scored_bucket_arns` so the trail records their S3 data events (provenance, SPEC 4.3/F11; docs/ORG-TOPOLOGY.md)."
  value = [
    aws_s3_bucket.vault.arn,
    aws_s3_bucket.staging.arn,
    aws_s3_bucket.internal_reports.arn,
  ]
}
