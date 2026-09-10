output "events_bucket" {
  value = aws_s3_bucket.events.bucket
}

output "datasets_bucket" {
  value = aws_s3_bucket.datasets.bucket
}

output "model_artifacts_bucket" {
  value = aws_s3_bucket.models.bucket
}

output "events_queue_url" {
  value = aws_sqs_queue.events.url
}

output "webhooks_queue_url" {
  value = aws_sqs_queue.webhooks.url
}

output "features_table_name" {
  value = aws_dynamodb_table.features.name
}

output "cognito_user_pool_id" {
  value = aws_cognito_user_pool.main.id
}

output "cognito_client_id" {
  value = aws_cognito_user_pool_client.dashboard.id
}

output "cognito_email_function_name" {
  value = var.email_from_address == null || trimspace(var.email_from_address) == "" ? null : aws_lambda_function.cognito_email[0].function_name
}

output "api_runtime_role_arn" {
  value = aws_iam_role.api_runtime.arn
}

output "worker_runtime_role_arn" {
  value = aws_iam_role.worker_runtime.arn
}

output "database_endpoint" {
  value     = var.enable_rds ? aws_db_instance.main[0].address : null
  sensitive = true
}

output "database_secret_arn" {
  value     = var.enable_rds ? aws_db_instance.main[0].master_user_secret[0].secret_arn : null
  sensitive = true
}

output "api_function_name" {
  value = var.enable_compute ? aws_lambda_function.api[0].function_name : null
}

output "worker_function_name" {
  value = var.enable_compute ? aws_lambda_function.worker[0].function_name : null
}

output "webhook_function_name" {
  value = var.enable_compute ? aws_lambda_function.webhook[0].function_name : null
}

output "database_migration_function_name" {
  value = var.enable_database_migration ? aws_lambda_function.database_migration[0].function_name : null
}

output "sagemaker_churn_endpoint_name" {
  value = var.enable_sagemaker_endpoint ? aws_sagemaker_endpoint.churn[0].name : null
}

output "api_url" {
  value = var.enable_compute ? aws_apigatewayv2_api.http[0].api_endpoint : null
}

output "email_identity_domain" {
  value = var.email_identity_domain
}

output "email_identity_verification_status" {
  value = var.email_identity_domain == null || trimspace(var.email_identity_domain) == "" ? null : aws_sesv2_email_identity.app[0].verified_for_sending_status
}

output "email_identity_dkim_tokens" {
  value = var.email_identity_domain == null || trimspace(var.email_identity_domain) == "" ? [] : try(aws_sesv2_email_identity.app[0].dkim_signing_attributes[0].tokens, [])
}
