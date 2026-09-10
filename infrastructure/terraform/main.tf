locals {
  name_prefix                      = "${var.project_name}-${var.environment}"
  sagemaker_artifact_hash          = substr(md5(try(filebase64sha256("${path.root}/../../${var.sagemaker_model_artifact_path}"), var.sagemaker_model_version)), 0, 12)
  sagemaker_model_resource_name    = "${local.name_prefix}-churn-${substr(local.sagemaker_artifact_hash, 0, 8)}"
  sagemaker_model_object_key       = "churn/${var.sagemaker_model_version}/${local.sagemaker_artifact_hash}/model.tar.gz"
  sagemaker_endpoint_resource_name = "${local.name_prefix}-churn-${substr(local.sagemaker_artifact_hash, 0, 8)}"
  sagemaker_runtime_endpoint_name  = var.enable_sagemaker_endpoint ? local.sagemaker_endpoint_resource_name : var.sagemaker_endpoint_name
  alerting_enabled                 = trimspace(var.alert_email == null ? "" : var.alert_email) != ""
  email_identity_domain            = trimspace(var.email_identity_domain == null ? "" : var.email_identity_domain)
  email_from_address               = trimspace(var.email_from_address == null ? "" : var.email_from_address)
  email_reply_to_address           = trimspace(var.email_reply_to_address == null ? "" : var.email_reply_to_address)
}

resource "aws_kms_key" "data" {
  description             = "${local.name_prefix} data encryption key"
  enable_key_rotation     = true
  deletion_window_in_days = var.environment == "production" ? 30 : 7
}

data "aws_caller_identity" "current" {}

resource "aws_kms_alias" "data" {
  name          = "alias/${local.name_prefix}-data"
  target_key_id = aws_kms_key.data.key_id
}

resource "aws_kms_key_policy" "data" {
  key_id = aws_kms_key.data.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "EnableAccountAdministration"
        Effect    = "Allow"
        Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
        Action    = "kms:*"
        Resource  = "*"
      },
      {
        Sid    = "AllowRuntimeRoles"
        Effect = "Allow"
        Principal = {
          AWS = concat(
            [
              aws_iam_role.api_runtime.arn,
              aws_iam_role.worker_runtime.arn,
            ],
            var.enable_sagemaker_endpoint || var.enable_sagemaker_retraining ? [aws_iam_role.sagemaker_execution[0].arn] : [],
            var.enable_sagemaker_retraining ? [aws_iam_role.ml_training_runtime[0].arn] : [],
          )
        }
        Action = [
          "kms:Decrypt",
          "kms:Encrypt",
          "kms:GenerateDataKey",
          "kms:DescribeKey",
        ]
        Resource = "*"
      },
    ]
  })
}

data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    effect = "Allow"

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }

    actions = ["sts:AssumeRole"]
  }
}

data "aws_internet_gateway" "vpc" {
  count = var.enable_compute && var.enable_nat_gateway ? 1 : 0

  filter {
    name   = "attachment.vpc-id"
    values = [var.vpc_id]
  }
}

data "aws_availability_zones" "available" {
  count = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  state = "available"
}

resource "aws_s3_bucket" "events" {
  bucket = "${local.name_prefix}-events-${var.bucket_suffix}"
}

resource "aws_s3_bucket" "datasets" {
  bucket = "${local.name_prefix}-datasets-${var.bucket_suffix}"
}

resource "aws_s3_bucket" "models" {
  bucket = "${local.name_prefix}-model-artifacts-${var.bucket_suffix}"
}

resource "aws_s3_bucket_ownership_controls" "events" {
  bucket = aws_s3_bucket.events.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_ownership_controls" "datasets" {
  bucket = aws_s3_bucket.datasets.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_ownership_controls" "models" {
  bucket = aws_s3_bucket.models.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "events" {
  bucket = aws_s3_bucket.events.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_public_access_block" "datasets" {
  bucket = aws_s3_bucket.datasets.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_public_access_block" "models" {
  bucket = aws_s3_bucket.models.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "events" {
  bucket = aws_s3_bucket.events.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "datasets" {
  bucket = aws_s3_bucket.datasets.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "models" {
  bucket = aws_s3_bucket.models.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_versioning" "events" {
  bucket = aws_s3_bucket.events.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "events" {
  bucket = aws_s3_bucket.events.id

  rule {
    id     = "event-retention"
    status = "Enabled"

    filter {}

    expiration {
      days = var.event_retention_days
    }

    noncurrent_version_expiration {
      noncurrent_days = var.event_retention_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_sqs_queue" "events_dlq" {
  name                      = "${local.name_prefix}-events-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "events" {
  name                       = "${local.name_prefix}-events"
  visibility_timeout_seconds = 180
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.events_dlq.arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue" "webhooks_dlq" {
  name                      = "${local.name_prefix}-webhooks-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "webhooks" {
  name                       = "${local.name_prefix}-webhooks"
  visibility_timeout_seconds = 120
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.webhooks_dlq.arn
    maxReceiveCount     = 5
  })
}

resource "aws_dynamodb_table" "features" {
  name         = "${local.name_prefix}-features"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.data.arn
  }
}

resource "aws_sesv2_email_identity" "app" {
  count          = local.email_identity_domain == "" ? 0 : 1
  email_identity = local.email_identity_domain
}

resource "aws_cognito_user_pool" "main" {
  name = "${local.name_prefix}-users"

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  deletion_protection      = var.environment == "production" ? "ACTIVE" : "INACTIVE"

  dynamic "email_configuration" {
    for_each = local.email_from_address == "" || local.email_identity_domain == "" ? [] : [1]

    content {
      email_sending_account  = "DEVELOPER"
      from_email_address     = local.email_from_address
      source_arn             = aws_sesv2_email_identity.app[0].arn
      reply_to_email_address = local.email_reply_to_address == "" ? null : local.email_reply_to_address
    }
  }

  dynamic "lambda_config" {
    for_each = local.email_from_address == "" || local.email_identity_domain == "" ? [] : [1]

    content {
      custom_message    = aws_lambda_function.cognito_email[0].arn
      post_confirmation = aws_lambda_function.cognito_email[0].arn
    }
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_numbers                  = true
    require_symbols                  = true
    require_uppercase                = true
    temporary_password_validity_days = 7
  }
}

resource "aws_cognito_user_pool_client" "dashboard" {
  name         = "${local.name_prefix}-dashboard"
  user_pool_id = aws_cognito_user_pool.main.id

  explicit_auth_flows = [
    "ALLOW_USER_PASSWORD_AUTH",
    "ALLOW_REFRESH_TOKEN_AUTH",
  ]
}

resource "aws_cloudwatch_log_group" "cognito_email" {
  count             = local.email_from_address == "" || local.email_identity_domain == "" ? 0 : 1
  name              = "/predictive/${var.environment}/cognito-email"
  retention_in_days = 30
}

resource "aws_iam_role" "cognito_email" {
  count              = local.email_from_address == "" || local.email_identity_domain == "" ? 0 : 1
  name               = "${local.name_prefix}-cognito-email"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

resource "aws_iam_role_policy" "cognito_email" {
  count = local.email_from_address == "" || local.email_identity_domain == "" ? 0 : 1
  name  = "${local.name_prefix}-cognito-email"
  role  = aws_iam_role.cognito_email[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = [aws_sesv2_email_identity.app[0].arn]
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.cognito_email[0].arn}:*"
      },
    ]
  })
}

resource "aws_lambda_function" "cognito_email" {
  count            = local.email_from_address == "" || local.email_identity_domain == "" ? 0 : 1
  function_name    = "${local.name_prefix}-cognito-email"
  role             = aws_iam_role.cognito_email[0].arn
  filename         = "${path.root}/../../.artifacts/lambda/predictive-cognito-email.zip"
  source_code_hash = try(filebase64sha256("${path.root}/../../.artifacts/lambda/predictive-cognito-email.zip"), null)
  handler          = "services.cognito_triggers.lambda_handler.handler"
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  memory_size      = 256
  timeout          = 10

  environment {
    variables = {
      EMAIL_FROM_ADDRESS     = local.email_from_address
      EMAIL_REPLY_TO_ADDRESS = local.email_reply_to_address
      APP_BASE_URL           = var.app_base_url
    }
  }

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.cognito_email[0].name
  }

  depends_on = [aws_cloudwatch_log_group.cognito_email]
}

resource "aws_lambda_permission" "cognito_custom_message" {
  count         = local.email_from_address == "" || local.email_identity_domain == "" ? 0 : 1
  statement_id  = "AllowCognitoCustomMessage"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.cognito_email[0].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.main.arn
}

resource "aws_lambda_permission" "cognito_post_confirmation" {
  count         = local.email_from_address == "" || local.email_identity_domain == "" ? 0 : 1
  statement_id  = "AllowCognitoPostConfirmation"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.cognito_email[0].function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.main.arn
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/predictive/${var.environment}/api"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "workers" {
  name              = "/predictive/${var.environment}/workers"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "webhooks" {
  name              = "/predictive/${var.environment}/webhooks"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "ml_training" {
  count             = var.enable_sagemaker_retraining ? 1 : 0
  name              = "/predictive/${var.environment}/ml-training"
  retention_in_days = 30
}

resource "aws_cloudwatch_log_group" "database_migration" {
  count             = var.enable_database_migration ? 1 : 0
  name              = "/predictive/${var.environment}/database-migration"
  retention_in_days = 30
}

resource "aws_sns_topic" "alerts" {
  name = "${local.name_prefix}-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  count     = trimspace(var.alert_email == null ? "" : var.alert_email) == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "terraform_data" "production_guard" {
  count = var.environment == "production" ? 1 : 0

  input = "production-configuration-guard"

  lifecycle {
    precondition {
      condition     = var.enable_rds && var.enable_compute && var.enable_database_migration
      error_message = "Production requires RDS, compute and database migration."
    }

    precondition {
      condition     = var.enable_nat_gateway || var.enable_interface_vpc_endpoints
      error_message = "Production private runtimes require either NAT egress or Interface VPC endpoints."
    }

    precondition {
      condition     = var.vpc_id != null && trimspace(var.vpc_id) != "" && length(var.private_subnet_ids) >= 2
      error_message = "Production requires a VPC and at least two private subnet IDs."
    }

    precondition {
      condition = alltrue([
        trimspace(var.bucket_suffix) != "",
        !strcontains(lower(var.bucket_suffix), "replace"),
        !strcontains(lower(var.bucket_suffix), "example"),
      ])
      error_message = "Production requires a real globally unique bucket suffix."
    }

    precondition {
      condition = !var.enable_stripe_billing || alltrue([
        can(regex("^arn:aws:secretsmanager:[^:]+:[0-9]{12}:secret:.+$", coalesce(var.stripe_secret_arn, ""))),
        can(regex("^arn:aws:secretsmanager:[^:]+:[0-9]{12}:secret:.+$", coalesce(var.stripe_webhook_secret_arn, ""))),
      ])
      error_message = "Production requires valid Stripe and Stripe webhook Secrets Manager ARNs."
    }

    precondition {
      condition = !var.enable_stripe_billing || alltrue([
        can(jsondecode(var.stripe_price_ids_json)),
        try(jsondecode(var.stripe_price_ids_json).starter, "") != "",
        try(jsondecode(var.stripe_price_ids_json).growth, "") != "",
        try(jsondecode(var.stripe_price_ids_json).scale, "") != "",
        !strcontains(lower(var.stripe_price_ids_json), "price_replace"),
      ])
      error_message = "Production requires non-placeholder Stripe Price IDs for starter, growth and scale."
    }

    precondition {
      condition = alltrue([
        startswith(var.stripe_success_url, "https://"),
        startswith(var.stripe_cancel_url, "https://"),
        !strcontains(var.stripe_success_url, "example.com"),
        !strcontains(var.stripe_cancel_url, "example.com"),
      ])
      error_message = "Production Stripe return URLs must be real HTTPS URLs."
    }

    precondition {
      condition = alltrue([
        length(var.cors_allowed_origins) > 0,
        alltrue([
          for origin in var.cors_allowed_origins : startswith(origin, "https://") && !strcontains(origin, "localhost") && !strcontains(origin, "127.0.0.1") && !strcontains(origin, "example.com")
        ]),
      ])
      error_message = "Production CORS origins must be real HTTPS origins without local development hosts."
    }

    precondition {
      condition     = can(regex("^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$", var.alert_email == null ? "" : var.alert_email))
      error_message = "Production requires a valid alert_email for SNS confirmation."
    }

    precondition {
      condition = local.email_from_address != "" && local.email_identity_domain != "" && alltrue([
        can(regex("^[^@[:space:]]+@[^@[:space:]]+\\.[^@[:space:]]+$", local.email_from_address)),
        endswith(lower(local.email_from_address), "@${lower(local.email_identity_domain)}"),
      ])
      error_message = "Production requires a valid SES domain identity and a From address inside that domain."
    }

    precondition {
      condition = alltrue([
        can(regex("^[A-Za-z0-9][A-Za-z0-9_.-]{1,127}$", var.sagemaker_model_version)),
        !strcontains(lower(var.sagemaker_model_version), "staging"),
        !strcontains(lower(var.sagemaker_model_version), "latest"),
        !strcontains(lower(var.sagemaker_model_version), "default"),
      ])
      error_message = "Production requires an approved immutable non-staging SageMaker model version."
    }

    precondition {
      condition     = fileexists("${path.root}/../../${var.sagemaker_model_artifact_path}")
      error_message = "Production requires the approved SageMaker model artifact to exist locally before apply."
    }
  }
}

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name_prefix}-monthly-cost"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = [format("Environment$%s", var.environment)]
  }

  cost_types {
    include_credit = false
    include_refund = false
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 80
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = 100
    threshold_type            = "PERCENTAGE"
    notification_type         = "ACTUAL"
    subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
  }
}

resource "aws_ce_anomaly_monitor" "service_costs" {
  count             = local.alerting_enabled ? 1 : 0
  name              = "Default-Services-Monitor"
  monitor_type      = "DIMENSIONAL"
  monitor_dimension = "SERVICE"
}

resource "aws_ce_anomaly_subscription" "service_costs" {
  count            = local.alerting_enabled ? 1 : 0
  name             = "Default-Services-Subscription"
  frequency        = "DAILY"
  monitor_arn_list = [aws_ce_anomaly_monitor.service_costs[0].arn]

  subscriber {
    type    = "EMAIL"
    address = var.alert_email
  }

  threshold_expression {
    dimension {
      key           = "ANOMALY_TOTAL_IMPACT_ABSOLUTE"
      match_options = ["GREATER_THAN_OR_EQUAL"]
      values        = [tostring(var.cost_anomaly_threshold_usd)]
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "api_errors" {
  count               = var.enable_compute ? 1 : 0
  alarm_name          = "${local.name_prefix}-api-errors"
  alarm_description   = "API Lambda returned at least one error in five minutes."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.api[0].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "event_queue_backlog" {
  alarm_name          = "${local.name_prefix}-event-queue-backlog"
  alarm_description   = "Event queue has messages waiting for processing."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.events.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 100
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "webhook_queue_backlog" {
  alarm_name          = "${local.name_prefix}-webhook-queue-backlog"
  alarm_description   = "Webhook queue has messages waiting for delivery."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.webhooks.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 10
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "sagemaker_errors" {
  count               = var.enable_sagemaker_endpoint ? 1 : 0
  alarm_name          = "${local.name_prefix}-sagemaker-errors"
  alarm_description   = "SageMaker endpoint returned invocation errors."
  namespace           = "AWS/SageMaker"
  metric_name         = "Invocation5XXErrors"
  dimensions          = { EndpointName = aws_sagemaker_endpoint.churn[0].name, VariantName = "AllTraffic" }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_dashboard" "operations" {
  dashboard_name = "${local.name_prefix}-operations"
  dashboard_body = jsonencode({
    widgets = [
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "Lambda errors"
          region = var.aws_region
          stat   = "Sum"
          period = 300
          metrics = var.enable_compute ? [
            ["AWS/Lambda", "Errors", "FunctionName", aws_lambda_function.api[0].function_name],
            ["AWS/Lambda", "Errors", "FunctionName", aws_lambda_function.worker[0].function_name],
            ["AWS/Lambda", "Errors", "FunctionName", aws_lambda_function.webhook[0].function_name],
          ] : []
        }
      },
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "Queue backlog"
          region = var.aws_region
          stat   = "Maximum"
          period = 300
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.events.name],
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.webhooks.name],
          ]
        }
      },
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "SageMaker latency and errors"
          region = var.aws_region
          stat   = "Average"
          period = 300
          metrics = var.enable_sagemaker_endpoint ? [
            ["AWS/SageMaker", "ModelLatency", "EndpointName", aws_sagemaker_endpoint.churn[0].name, "VariantName", "AllTraffic"],
            ["AWS/SageMaker", "Invocation5XXErrors", "EndpointName", aws_sagemaker_endpoint.churn[0].name, "VariantName", "AllTraffic"],
          ] : []
        }
      },
    ]
  })
}

resource "aws_iam_role" "api_runtime" {
  name               = "${local.name_prefix}-api-runtime"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

resource "aws_iam_role_policy" "api_runtime" {
  name = "${local.name_prefix}-api-runtime"
  role = aws_iam_role.api_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = "${aws_cloudwatch_log_group.api.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = local.email_identity_domain == "" ? ["*"] : [aws_sesv2_email_identity.app[0].arn]
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = [aws_sqs_queue.events.arn, aws_sqs_queue.webhooks.arn]
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:Scan",
          "dynamodb:DeleteItem",
        ]
        Resource = aws_dynamodb_table.features.arn
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
        Resource = aws_kms_key.data.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.events.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucketVersions"]
        Resource = aws_s3_bucket.events.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:DeleteObject", "s3:DeleteObjectVersion"]
        Resource = "${aws_s3_bucket.events.arn}/*"
      },
    ]
  })
}

resource "aws_iam_role_policy" "api_sagemaker_runtime" {
  count = var.enable_sagemaker_endpoint ? 1 : 0
  name  = "${local.name_prefix}-api-sagemaker-runtime"
  role  = aws_iam_role.api_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["sagemaker:InvokeEndpoint"]
      Resource = aws_sagemaker_endpoint.churn[0].arn
    }]
  })
}

resource "aws_iam_role" "worker_runtime" {
  name               = "${local.name_prefix}-worker-runtime"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

resource "aws_iam_role" "sagemaker_execution" {
  count = var.enable_sagemaker_endpoint || var.enable_sagemaker_retraining ? 1 : 0
  name  = "${local.name_prefix}-sagemaker-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "sts:AssumeRole"
      Principal = {
        Service = "sagemaker.amazonaws.com"
      }
    }]
  })
}

resource "aws_iam_role_policy" "sagemaker_execution" {
  count = var.enable_sagemaker_endpoint || var.enable_sagemaker_retraining ? 1 : 0
  name  = "${local.name_prefix}-sagemaker-execution"
  role  = aws_iam_role.sagemaker_execution[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
        Resource = ["${aws_s3_bucket.models.arn}/churn/*", "${aws_s3_bucket.datasets.arn}/training/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
        Resource = aws_kms_key.data.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.models.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "*"
      },
    ]
  })
}

resource "aws_iam_role_policy" "worker_runtime" {
  name = "${local.name_prefix}-worker-runtime"
  role = aws_iam_role.worker_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = "${aws_cloudwatch_log_group.workers.arn}:*"
      },
      {
        Effect = "Allow"
        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:GetQueueAttributes",
          "sqs:ChangeMessageVisibility",
        ]
        Resource = [aws_sqs_queue.events.arn, aws_sqs_queue.events_dlq.arn]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = "${aws_s3_bucket.events.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey"]
        Resource = aws_kms_key.data.arn
      },
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
        ]
        Resource = aws_dynamodb_table.features.arn
      },
    ]
  })
}

resource "aws_iam_role" "webhook_runtime" {
  name               = "${local.name_prefix}-webhook-runtime"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

resource "aws_iam_role" "database_migration" {
  count              = var.enable_database_migration ? 1 : 0
  name               = "${local.name_prefix}-database-migration"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

resource "aws_iam_role_policy" "database_migration" {
  count = var.enable_database_migration ? 1 : 0
  name  = "${local.name_prefix}-database-migration"
  role  = aws_iam_role.database_migration[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.database_migration[0].arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue"]
        Resource = aws_db_instance.main[0].master_user_secret[0].secret_arn
      },
    ]
  })
}

resource "aws_iam_role_policy" "webhook_runtime" {
  name = "${local.name_prefix}-webhook-runtime"
  role = aws_iam_role.webhook_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.webhooks.arn}:*"
      },
      {
        Effect = "Allow"
        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:GetQueueAttributes",
          "sqs:ChangeMessageVisibility",
          "sqs:SendMessage",
        ]
        Resource = [aws_sqs_queue.webhooks.arn, aws_sqs_queue.webhooks_dlq.arn]
      },
    ]
  })
}

resource "aws_iam_role" "ml_training_runtime" {
  count              = var.enable_sagemaker_retraining ? 1 : 0
  name               = "${local.name_prefix}-ml-training-runtime"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

resource "aws_iam_role_policy" "ml_training_runtime" {
  count = var.enable_sagemaker_retraining ? 1 : 0
  name  = "${local.name_prefix}-ml-training-runtime"
  role  = aws_iam_role.ml_training_runtime[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.ml_training[0].arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["sagemaker:CreateTrainingJob", "sagemaker:DescribeTrainingJob"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = aws_iam_role.sagemaker_execution[0].arn
      },
      {
        Effect = "Allow"
        Action = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
        Resource = [
          "${aws_s3_bucket.datasets.arn}/training/*",
          "${aws_s3_bucket.models.arn}/training/*",
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"]
        Resource = aws_kms_key.data.arn
      },
    ]
  })
}

resource "aws_iam_role_policy" "api_vpc_runtime" {
  count = var.enable_compute ? 1 : 0
  name  = "${local.name_prefix}-api-vpc-runtime"
  role  = aws_iam_role.api_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ec2:CreateNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DeleteNetworkInterface",
      ]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "worker_vpc_runtime" {
  count = var.enable_compute ? 1 : 0
  name  = "${local.name_prefix}-worker-vpc-runtime"
  role  = aws_iam_role.worker_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ec2:CreateNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DeleteNetworkInterface",
      ]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "webhook_vpc_runtime" {
  count = var.enable_compute ? 1 : 0
  name  = "${local.name_prefix}-webhook-vpc-runtime"
  role  = aws_iam_role.webhook_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ec2:CreateNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DeleteNetworkInterface",
      ]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "database_migration_vpc_runtime" {
  count = var.enable_database_migration ? 1 : 0
  name  = "${local.name_prefix}-database-migration-vpc-runtime"
  role  = aws_iam_role.database_migration[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ec2:CreateNetworkInterface",
        "ec2:DescribeNetworkInterfaces",
        "ec2:DeleteNetworkInterface",
      ]
      Resource = "*"
    }]
  })
}

resource "aws_iam_role_policy" "api_database_secret" {
  count = var.enable_rds ? 1 : 0
  name  = "${local.name_prefix}-api-database-secret"
  role  = aws_iam_role.api_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = aws_db_instance.main[0].master_user_secret[0].secret_arn
    }]
  })
}

resource "aws_iam_role_policy" "api_stripe_secrets" {
  count = var.enable_compute && length(compact([
    var.stripe_secret_arn == null ? "" : var.stripe_secret_arn,
    var.stripe_webhook_secret_arn == null ? "" : var.stripe_webhook_secret_arn,
  ])) > 0 ? 1 : 0
  name = "${local.name_prefix}-api-stripe-secrets"
  role = aws_iam_role.api_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["secretsmanager:GetSecretValue"]
      Resource = compact([
        var.stripe_secret_arn == null ? "" : var.stripe_secret_arn,
        var.stripe_webhook_secret_arn == null ? "" : var.stripe_webhook_secret_arn,
      ])
    }]
  })
}

resource "aws_iam_role_policy" "worker_database_secret" {
  count = var.enable_rds ? 1 : 0
  name  = "${local.name_prefix}-worker-database-secret"
  role  = aws_iam_role.worker_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = aws_db_instance.main[0].master_user_secret[0].secret_arn
    }]
  })
}

resource "aws_iam_role_policy" "webhook_database_secret" {
  count = var.enable_rds ? 1 : 0
  name  = "${local.name_prefix}-webhook-database-secret"
  role  = aws_iam_role.webhook_runtime.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["secretsmanager:GetSecretValue"]
      Resource = aws_db_instance.main[0].master_user_secret[0].secret_arn
    }]
  })
}

resource "aws_security_group" "lambda" {
  count       = var.enable_compute ? 1 : 0
  name        = "${local.name_prefix}-lambda"
  description = "Runtime security group for Predictive Lambda functions"
  vpc_id      = var.vpc_id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "database" {
  count       = var.enable_rds && var.db_security_group_id == null ? 1 : 0
  name        = "${local.name_prefix}-database"
  description = "Private PostgreSQL access from Predictive Lambda"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = var.enable_compute ? [aws_security_group.lambda[0].id] : []
    cidr_blocks     = var.enable_compute ? [] : [var.vpc_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "vpc_endpoints" {
  count       = var.enable_compute && var.enable_interface_vpc_endpoints ? 1 : 0
  name        = "${local.name_prefix}-vpc-endpoints"
  description = "Private AWS service endpoints for Predictive Lambda"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [aws_security_group.lambda[0].id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

data "aws_route_tables" "vpc" {
  count  = var.enable_compute ? 1 : 0
  vpc_id = var.vpc_id
}

resource "aws_subnet" "nat_public" {
  count                   = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  vpc_id                  = var.vpc_id
  cidr_block              = var.nat_public_subnet_cidr
  availability_zone       = data.aws_availability_zones.available[0].names[0]
  map_public_ip_on_launch = true

  tags = {
    Name = "${local.name_prefix}-nat-public"
  }
}

resource "aws_route_table" "nat_public" {
  count  = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  vpc_id = var.vpc_id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = data.aws_internet_gateway.vpc[0].id
  }
}

resource "aws_route_table_association" "nat_public" {
  count          = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  subnet_id      = aws_subnet.nat_public[0].id
  route_table_id = aws_route_table.nat_public[0].id
}

resource "aws_eip" "nat" {
  count  = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  domain = "vpc"
}

resource "aws_nat_gateway" "main" {
  count         = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.nat_public[0].id

  depends_on = [aws_route_table_association.nat_public]
}

resource "aws_route_table" "private" {
  count  = var.enable_compute && var.enable_nat_gateway ? 1 : 0
  vpc_id = var.vpc_id

  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.main[0].id
  }
}

resource "aws_route_table_association" "private" {
  for_each = var.enable_compute && var.enable_nat_gateway ? toset(var.private_subnet_ids) : toset([])

  subnet_id      = each.value
  route_table_id = aws_route_table.private[0].id
}

resource "aws_vpc_endpoint" "s3" {
  count             = var.enable_compute ? 1 : 0
  vpc_id            = var.vpc_id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = data.aws_route_tables.vpc[0].ids
}

resource "aws_vpc_endpoint" "dynamodb" {
  count             = var.enable_compute ? 1 : 0
  vpc_id            = var.vpc_id
  service_name      = "com.amazonaws.${var.aws_region}.dynamodb"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = data.aws_route_tables.vpc[0].ids
}

resource "aws_vpc_endpoint" "sqs" {
  count               = var.enable_compute && var.enable_interface_vpc_endpoints ? 1 : 0
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.aws_region}.sqs"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.private_subnet_ids
  security_group_ids  = [aws_security_group.vpc_endpoints[0].id]
  private_dns_enabled = true
}

resource "aws_vpc_endpoint" "secretsmanager" {
  count               = var.enable_compute && var.enable_interface_vpc_endpoints ? 1 : 0
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.aws_region}.secretsmanager"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.private_subnet_ids
  security_group_ids  = [aws_security_group.vpc_endpoints[0].id]
  private_dns_enabled = true
}

resource "aws_vpc_endpoint" "logs" {
  count               = var.enable_compute && var.enable_interface_vpc_endpoints ? 1 : 0
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.aws_region}.logs"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.private_subnet_ids
  security_group_ids  = [aws_security_group.vpc_endpoints[0].id]
  private_dns_enabled = true
}

resource "aws_vpc_endpoint" "cognito_idp" {
  count               = var.enable_compute && var.enable_interface_vpc_endpoints ? 1 : 0
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${var.aws_region}.cognito-idp"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.private_subnet_ids
  security_group_ids  = [aws_security_group.vpc_endpoints[0].id]
  private_dns_enabled = true
}

resource "aws_db_subnet_group" "main" {
  count      = var.enable_rds ? 1 : 0
  name       = "${local.name_prefix}-db"
  subnet_ids = var.private_subnet_ids
}

resource "aws_db_instance" "main" {
  count                       = var.enable_rds ? 1 : 0
  identifier                  = "${local.name_prefix}-postgres"
  engine                      = "postgres"
  engine_version              = "16"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  max_allocated_storage       = 100
  db_name                     = "predictive"
  username                    = "predictive_admin"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.main[0].name
  vpc_security_group_ids      = [coalesce(var.db_security_group_id, aws_security_group.database[0].id)]
  publicly_accessible         = false
  backup_retention_period     = var.environment == "production" ? 7 : 1
  backup_window               = "03:00-03:30"
  maintenance_window          = "sun:04:00-sun:04:30"
  copy_tags_to_snapshot       = true
  apply_immediately           = var.environment != "production"
  skip_final_snapshot         = var.environment != "production"
  deletion_protection         = var.environment == "production"
  storage_encrypted           = true
}

resource "aws_s3_object" "sagemaker_churn_model" {
  count                  = var.enable_sagemaker_endpoint ? 1 : 0
  bucket                 = aws_s3_bucket.models.id
  key                    = "churn/${var.sagemaker_model_version}/model.tar.gz"
  source                 = "${path.root}/../../${var.sagemaker_model_artifact_path}"
  server_side_encryption = "aws:kms"
  kms_key_id             = aws_kms_key.data.arn

  lifecycle {
    ignore_changes = [source]
  }
}

resource "aws_s3_object" "sagemaker_churn_model_versioned" {
  count                  = var.enable_sagemaker_endpoint ? 1 : 0
  bucket                 = aws_s3_bucket.models.id
  key                    = local.sagemaker_model_object_key
  source                 = "${path.root}/../../${var.sagemaker_model_artifact_path}"
  server_side_encryption = "aws:kms"
  kms_key_id             = aws_kms_key.data.arn
}

resource "aws_s3_object" "sagemaker_training_source" {
  count                  = var.enable_sagemaker_retraining ? 1 : 0
  bucket                 = aws_s3_bucket.datasets.id
  key                    = "training/${var.sagemaker_model_version}/source.tar.gz"
  source                 = "${path.root}/../../${var.sagemaker_training_source_path}"
  server_side_encryption = "aws:kms"
  kms_key_id             = aws_kms_key.data.arn
}

resource "aws_s3_object" "sagemaker_training_dataset" {
  count                  = var.enable_sagemaker_retraining ? 1 : 0
  bucket                 = aws_s3_bucket.datasets.id
  key                    = "training/${var.sagemaker_model_version}/synthetic.csv"
  source                 = "${path.root}/../../${var.sagemaker_training_dataset_path}"
  server_side_encryption = "aws:kms"
  kms_key_id             = aws_kms_key.data.arn
}

resource "aws_sagemaker_model_package_group" "churn" {
  count                           = var.enable_sagemaker_endpoint || var.enable_sagemaker_retraining ? 1 : 0
  model_package_group_name        = "${local.name_prefix}-churn"
  model_package_group_description = "Predictive churn model versions"
}

resource "aws_sagemaker_model" "churn" {
  count              = var.enable_sagemaker_endpoint ? 1 : 0
  name               = local.sagemaker_model_resource_name
  execution_role_arn = aws_iam_role.sagemaker_execution[0].arn

  primary_container {
    image          = var.sagemaker_sklearn_image_uri
    model_data_url = "s3://${aws_s3_bucket.models.bucket}/${aws_s3_object.sagemaker_churn_model_versioned[0].key}"
    environment = {
      SAGEMAKER_PROGRAM             = "inference.py"
      SAGEMAKER_SUBMIT_DIRECTORY    = "/opt/ml/model"
      SAGEMAKER_CONTAINER_LOG_LEVEL = "20"
    }
  }
}

resource "aws_sagemaker_endpoint_configuration" "churn" {
  count = var.enable_sagemaker_endpoint ? 1 : 0
  name  = local.sagemaker_model_resource_name

  production_variants {
    variant_name           = "AllTraffic"
    model_name             = aws_sagemaker_model.churn[0].name
    initial_instance_count = 1
    instance_type          = "ml.t2.medium"
    initial_variant_weight = 1
  }
}

resource "aws_sagemaker_endpoint" "churn" {
  count                = var.enable_sagemaker_endpoint ? 1 : 0
  name                 = local.sagemaker_endpoint_resource_name
  endpoint_config_name = aws_sagemaker_endpoint_configuration.churn[0].name

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lambda_function" "api" {
  count            = var.enable_compute ? 1 : 0
  function_name    = "${local.name_prefix}-api"
  role             = aws_iam_role.api_runtime.arn
  filename         = "${path.root}/../../.artifacts/lambda/predictive-api.zip"
  source_code_hash = try(filebase64sha256("${path.root}/../../.artifacts/lambda/predictive-api.zip"), null)
  handler          = "services.api.lambda_handler.handler"
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  memory_size      = 512
  timeout          = 30

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.api.name
  }

  environment {
    variables = {
      ENVIRONMENT                = var.environment
      EVENT_QUEUE_URL            = aws_sqs_queue.events.url
      WEBHOOK_QUEUE_URL          = aws_sqs_queue.webhooks.url
      EVENTS_BUCKET              = aws_s3_bucket.events.bucket
      EVENTS_KMS_KEY_ID          = aws_kms_key.data.arn
      FEATURES_TABLE_NAME        = aws_dynamodb_table.features.name
      DATABASE_SECRET_ARN        = var.enable_rds ? aws_db_instance.main[0].master_user_secret[0].secret_arn : ""
      DATABASE_HOST              = var.enable_rds ? aws_db_instance.main[0].address : ""
      DATABASE_PORT              = "5432"
      DATABASE_NAME              = "predictive"
      COGNITO_CLIENT_ID          = aws_cognito_user_pool_client.dashboard.id
      EMAIL_FROM_ADDRESS         = local.email_from_address
      EMAIL_REPLY_TO_ADDRESS     = local.email_reply_to_address
      AUTH_SIGNUP_MODE           = var.auth_signup_mode
      AUTH_SIGNUP_ALLOWED_EMAILS = join(",", var.auth_signup_allowed_emails)
      SAGEMAKER_ENDPOINT_NAME    = local.sagemaker_runtime_endpoint_name
      SAGEMAKER_MODEL_VERSION    = var.sagemaker_model_version
      STRIPE_SECRET_ARN          = var.stripe_secret_arn == null ? "" : var.stripe_secret_arn
      STRIPE_WEBHOOK_SECRET_ARN  = var.stripe_webhook_secret_arn == null ? "" : var.stripe_webhook_secret_arn
      STRIPE_PRICE_IDS_JSON      = var.stripe_price_ids_json
      STRIPE_SUCCESS_URL         = var.stripe_success_url
      STRIPE_CANCEL_URL          = var.stripe_cancel_url
      STRIPE_BILLING_ENABLED     = tostring(var.enable_stripe_billing)
      CORS_ALLOWED_ORIGINS       = join(",", var.cors_allowed_origins)
    }
  }

  vpc_config {
    subnet_ids         = var.private_subnet_ids
    security_group_ids = [aws_security_group.lambda[0].id]
  }

  depends_on = [aws_cloudwatch_log_group.api]
}

resource "aws_lambda_function" "worker" {
  count            = var.enable_compute ? 1 : 0
  function_name    = "${local.name_prefix}-event-worker"
  role             = aws_iam_role.worker_runtime.arn
  filename         = "${path.root}/../../.artifacts/lambda/predictive-worker.zip"
  source_code_hash = try(filebase64sha256("${path.root}/../../.artifacts/lambda/predictive-worker.zip"), null)
  handler          = "services.event_worker.lambda_handler.handler"
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  memory_size      = 512
  timeout          = 120

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.workers.name
  }

  environment {
    variables = {
      ENVIRONMENT             = var.environment
      EVENT_QUEUE_URL         = aws_sqs_queue.events.url
      EVENTS_BUCKET           = aws_s3_bucket.events.bucket
      EVENTS_KMS_KEY_ID       = aws_kms_key.data.arn
      FEATURES_TABLE_NAME     = aws_dynamodb_table.features.name
      DATABASE_SECRET_ARN     = var.enable_rds ? aws_db_instance.main[0].master_user_secret[0].secret_arn : ""
      DATABASE_HOST           = var.enable_rds ? aws_db_instance.main[0].address : ""
      DATABASE_PORT           = "5432"
      DATABASE_NAME           = "predictive"
      COGNITO_CLIENT_ID       = aws_cognito_user_pool_client.dashboard.id
      SAGEMAKER_ENDPOINT_NAME = local.sagemaker_runtime_endpoint_name
      SAGEMAKER_MODEL_VERSION = var.sagemaker_model_version
    }
  }

  vpc_config {
    subnet_ids         = var.private_subnet_ids
    security_group_ids = [aws_security_group.lambda[0].id]
  }

  depends_on = [aws_cloudwatch_log_group.workers]
}

resource "aws_lambda_event_source_mapping" "events" {
  count                              = var.enable_compute ? 1 : 0
  event_source_arn                   = aws_sqs_queue.events.arn
  function_name                      = aws_lambda_function.worker[0].arn
  batch_size                         = 10
  maximum_batching_window_in_seconds = 5
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = 5
  }
}

resource "aws_lambda_function" "webhook" {
  count            = var.enable_compute ? 1 : 0
  function_name    = "${local.name_prefix}-webhook-worker"
  role             = aws_iam_role.webhook_runtime.arn
  filename         = "${path.root}/../../.artifacts/lambda/predictive-webhook.zip"
  source_code_hash = try(filebase64sha256("${path.root}/../../.artifacts/lambda/predictive-webhook.zip"), null)
  handler          = "services.webhook_worker.lambda_handler.handler"
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  memory_size      = 512
  timeout          = 30

  logging_config {
    log_format = "JSON"
    log_group  = aws_cloudwatch_log_group.webhooks.name
  }

  environment {
    variables = {
      ENVIRONMENT         = var.environment
      WEBHOOK_QUEUE_URL   = aws_sqs_queue.webhooks.url
      DATABASE_SECRET_ARN = var.enable_rds ? aws_db_instance.main[0].master_user_secret[0].secret_arn : ""
      DATABASE_HOST       = var.enable_rds ? aws_db_instance.main[0].address : ""
      DATABASE_PORT       = "5432"
      DATABASE_NAME       = "predictive"
    }
  }

  vpc_config {
    subnet_ids         = var.private_subnet_ids
    security_group_ids = [aws_security_group.lambda[0].id]
  }

  depends_on = [aws_cloudwatch_log_group.webhooks]
}

resource "aws_lambda_function" "database_migration" {
  count            = var.enable_database_migration ? 1 : 0
  function_name    = "${local.name_prefix}-database-migration"
  role             = aws_iam_role.database_migration[0].arn
  filename         = "${path.root}/../../.artifacts/lambda/predictive-api.zip"
  source_code_hash = try(filebase64sha256("${path.root}/../../.artifacts/lambda/predictive-api.zip"), null)
  handler          = "services.api.migration_handler.handler"
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  memory_size      = 512
  timeout          = 120

  environment {
    variables = {
      ENVIRONMENT         = var.environment
      DATABASE_SECRET_ARN = var.enable_rds ? aws_db_instance.main[0].master_user_secret[0].secret_arn : ""
      DATABASE_HOST       = var.enable_rds ? aws_db_instance.main[0].address : ""
      DATABASE_PORT       = "5432"
      DATABASE_NAME       = "predictive"
    }
  }

  vpc_config {
    subnet_ids         = var.private_subnet_ids
    security_group_ids = [aws_security_group.lambda[0].id]
  }

  depends_on = [aws_cloudwatch_log_group.database_migration]
}

resource "aws_lambda_event_source_mapping" "webhooks" {
  count                              = var.enable_compute ? 1 : 0
  event_source_arn                   = aws_sqs_queue.webhooks.arn
  function_name                      = aws_lambda_function.webhook[0].arn
  batch_size                         = 10
  maximum_batching_window_in_seconds = 5
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = 5
  }
}

resource "aws_lambda_function" "ml_training" {
  count            = var.enable_sagemaker_retraining ? 1 : 0
  function_name    = "${local.name_prefix}-ml-training"
  role             = aws_iam_role.ml_training_runtime[0].arn
  filename         = "${path.root}/../../.artifacts/lambda/predictive-ml-training.zip"
  source_code_hash = try(filebase64sha256("${path.root}/../../.artifacts/lambda/predictive-ml-training.zip"), null)
  handler          = "services.ml_worker.sagemaker_launcher.handler"
  runtime          = "python3.12"
  architectures    = ["x86_64"]
  memory_size      = 256
  timeout          = 30

  environment {
    variables = {
      SAGEMAKER_TRAINING_JOB_PREFIX    = "${local.name_prefix}-churn"
      SAGEMAKER_TRAINING_ROLE_ARN      = aws_iam_role.sagemaker_execution[0].arn
      SAGEMAKER_TRAINING_IMAGE_URI     = var.sagemaker_sklearn_image_uri
      SAGEMAKER_TRAINING_SOURCE_S3_URI = "s3://${aws_s3_bucket.datasets.bucket}/training/${var.sagemaker_model_version}/source.tar.gz"
      SAGEMAKER_TRAINING_INPUT_S3_URI  = "s3://${aws_s3_bucket.datasets.bucket}/training/${var.sagemaker_model_version}/"
      SAGEMAKER_TRAINING_OUTPUT_S3_URI = "s3://${aws_s3_bucket.models.bucket}/training/"
      SAGEMAKER_TRAINING_INSTANCE_TYPE = var.sagemaker_training_instance_type
    }
  }

  depends_on = [aws_cloudwatch_log_group.ml_training]
}

resource "aws_cloudwatch_event_rule" "sagemaker_retraining" {
  count               = var.enable_sagemaker_retraining ? 1 : 0
  name                = "${local.name_prefix}-sagemaker-retraining"
  description         = "Starts the scheduled churn retraining job."
  schedule_expression = var.retraining_schedule
}

resource "aws_cloudwatch_event_target" "sagemaker_retraining" {
  count     = var.enable_sagemaker_retraining ? 1 : 0
  rule      = aws_cloudwatch_event_rule.sagemaker_retraining[0].name
  target_id = "ml-training"
  arn       = aws_lambda_function.ml_training[0].arn
}

resource "aws_lambda_permission" "sagemaker_retraining" {
  count         = var.enable_sagemaker_retraining ? 1 : 0
  statement_id  = "AllowEventBridgeRetraining"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.ml_training[0].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.sagemaker_retraining[0].arn
}

resource "aws_apigatewayv2_api" "http" {
  count         = var.enable_compute ? 1 : 0
  name          = "${local.name_prefix}-http"
  protocol_type = "HTTP"

  cors_configuration {
    allow_headers = ["authorization", "content-type", "idempotency-key", "x-api-key"]
    allow_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
    allow_origins = var.cors_allowed_origins
  }
}

resource "aws_apigatewayv2_authorizer" "cognito" {
  count            = var.enable_compute ? 1 : 0
  api_id           = aws_apigatewayv2_api.http[0].id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "${local.name_prefix}-cognito"

  jwt_configuration {
    audience = [aws_cognito_user_pool_client.dashboard.id]
    issuer   = "https://cognito-idp.${var.aws_region}.amazonaws.com/${aws_cognito_user_pool.main.id}"
  }
}

resource "aws_apigatewayv2_integration" "api" {
  count                  = var.enable_compute ? 1 : 0
  api_id                 = aws_apigatewayv2_api.http[0].id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api[0].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "public_root" {
  count     = var.enable_compute ? 1 : 0
  api_id    = aws_apigatewayv2_api.http[0].id
  route_key = "ANY /"
  target    = "integrations/${aws_apigatewayv2_integration.api[0].id}"
}

resource "aws_apigatewayv2_route" "public_proxy" {
  count     = var.enable_compute ? 1 : 0
  api_id    = aws_apigatewayv2_api.http[0].id
  route_key = "ANY /{proxy+}"
  target    = "integrations/${aws_apigatewayv2_integration.api[0].id}"
}

resource "aws_apigatewayv2_route" "admin_workspaces" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "ANY /v1/workspaces"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_workspace_keys" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "ANY /v1/workspaces/{workspace_id}/api-keys"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_workspace_export" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "GET /v1/workspaces/{workspace_id}/export"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_api_keys_list" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "GET /v1/workspaces/{workspace_id}/api-keys"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_api_key_revoke" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "DELETE /v1/workspaces/{workspace_id}/api-keys/{key_id}"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_api_key_rotate" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "POST /v1/workspaces/{workspace_id}/api-keys/{key_id}/rotate"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_workspace_delete" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "DELETE /v1/workspaces/{workspace_id}"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_me" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "ANY /v1/me"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_onboarding" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "ANY /v1/onboarding/bootstrap"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_model_registration" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "POST /v1/workspaces/{workspace_id}/models/churn/versions"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_model_promotion" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "POST /v1/workspaces/{workspace_id}/models/churn/versions/{version}/promote"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_billing_checkout" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "POST /v1/workspaces/{workspace_id}/billing/checkout"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_billing_portal" {
  count              = var.enable_compute ? 1 : 0
  api_id             = aws_apigatewayv2_api.http[0].id
  route_key          = "POST /v1/workspaces/{workspace_id}/billing/portal"
  target             = "integrations/${aws_apigatewayv2_integration.api[0].id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito[0].id
}

resource "aws_apigatewayv2_route" "admin_options" {
  for_each = var.enable_compute ? toset([
    "OPTIONS /v1/me",
    "OPTIONS /v1/onboarding/bootstrap",
    "OPTIONS /v1/workspaces",
    "OPTIONS /v1/workspaces/{workspace_id}",
    "OPTIONS /v1/workspaces/{workspace_id}/api-keys",
    "OPTIONS /v1/workspaces/{workspace_id}/api-keys/{key_id}",
    "OPTIONS /v1/workspaces/{workspace_id}/export",
    "OPTIONS /v1/workspaces/{workspace_id}/models/churn/versions",
    "OPTIONS /v1/workspaces/{workspace_id}/models/churn/versions/{version}/promote",
    "OPTIONS /v1/workspaces/{workspace_id}/billing/checkout",
    "OPTIONS /v1/workspaces/{workspace_id}/billing/portal",
  ]) : toset([])

  api_id    = aws_apigatewayv2_api.http[0].id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.api[0].id}"
}

resource "aws_apigatewayv2_stage" "default" {
  count       = var.enable_compute ? 1 : 0
  api_id      = aws_apigatewayv2_api.http[0].id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = var.api_throttling_burst_limit
    throttling_rate_limit  = var.api_throttling_rate_limit
  }
}

resource "aws_lambda_permission" "api_gateway" {
  count         = var.enable_compute ? 1 : 0
  statement_id  = "AllowHttpApiInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api[0].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http[0].execution_arn}/*/*"
}
