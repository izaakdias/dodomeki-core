variable "project_name" {
  type    = string
  default = "predictive"
}

variable "environment" {
  type    = string
  default = "staging"
}

variable "aws_region" {
  type    = string
  default = "sa-east-1"
}

variable "cors_allowed_origins" {
  type        = list(string)
  description = "Explicit browser origins allowed to call the API."
  default     = ["http://127.0.0.1:3000", "http://localhost:3000"]
}

variable "app_base_url" {
  type        = string
  default     = "http://localhost:3000"
  description = "Canonical dashboard URL used in transactional email calls to action."
}

variable "auth_signup_mode" {
  type        = string
  default     = "open"
  description = "Public signup policy: open, allowlist, or waitlist."

  validation {
    condition     = contains(["open", "allowlist", "waitlist"], var.auth_signup_mode)
    error_message = "auth_signup_mode must be open, allowlist, or waitlist."
  }
}

variable "auth_signup_allowed_emails" {
  type        = list(string)
  default     = []
  description = "Lower-volume early-access emails allowed to complete signup when auth_signup_mode is allowlist."
}

variable "bucket_suffix" {
  type        = string
  description = "Globally unique suffix for S3 bucket names."
}

variable "event_retention_days" {
  type        = number
  default     = 30
  description = "Automatic retention for raw event objects and noncurrent versions."
}

variable "monthly_budget_usd" {
  type        = number
  default     = 80
  description = "Monthly AWS cost budget used for forecast and actual alerts."
}

variable "alert_email" {
  type        = string
  default     = null
  description = "Optional email subscription for CloudWatch and budget alerts."
}

variable "email_identity_domain" {
  type        = string
  default     = null
  description = "SES domain identity used for Cognito and transactional email."
}

variable "email_from_address" {
  type        = string
  default     = null
  description = "Verified SES From address used for Cognito and transactional email."
}

variable "email_reply_to_address" {
  type        = string
  default     = null
  description = "Optional Reply-To address for transactional email."
}

variable "cost_anomaly_threshold_usd" {
  type        = number
  default     = 1
  description = "Minimum absolute impact in USD for a daily Cost Anomaly Detection email alert."

  validation {
    condition     = var.cost_anomaly_threshold_usd > 0
    error_message = "cost_anomaly_threshold_usd must be greater than zero."
  }
}

variable "api_throttling_burst_limit" {
  type        = number
  default     = 100
  description = "Maximum burst requests accepted by the HTTP API stage."
}

variable "api_throttling_rate_limit" {
  type        = number
  default     = 50
  description = "Steady-state requests per second accepted by the HTTP API stage."
}

variable "enable_rds" {
  type    = bool
  default = false
}

variable "enable_compute" {
  type    = bool
  default = false
}

variable "enable_database_migration" {
  type        = bool
  default     = false
  description = "Provision the one-shot private-VPC Lambda used to apply Alembic migrations."
}

variable "enable_nat_gateway" {
  type        = bool
  default     = false
  description = "Create a public NAT subnet and private routes for VPC workloads that need outbound HTTPS."
}

variable "enable_interface_vpc_endpoints" {
  type        = bool
  default     = true
  description = "Provision paid Interface VPC endpoints. Disable when low-volume runtimes already use a NAT gateway."
}

variable "enable_sagemaker_endpoint" {
  type        = bool
  default     = false
  description = "Provision the production churn SageMaker endpoint."
}

variable "enable_sagemaker_retraining" {
  type        = bool
  default     = false
  description = "Provision the optional Lambda and EventBridge launcher for managed churn retraining."
}

variable "retraining_schedule" {
  type        = string
  default     = "rate(7 days)"
  description = "EventBridge schedule used when managed retraining is enabled."
}

variable "sagemaker_training_source_path" {
  type        = string
  default     = ".artifacts/sagemaker/training-source.tar.gz"
  description = "Workspace-relative source archive for the managed SageMaker training job."
}

variable "sagemaker_training_dataset_path" {
  type        = string
  default     = ".artifacts/sagemaker/synthetic.csv"
  description = "Workspace-relative CSV dataset uploaded to the managed training input channel."
}

variable "sagemaker_training_instance_type" {
  type        = string
  default     = "ml.t2.medium"
  description = "SageMaker training instance type. Keep aligned with account quota."
}

variable "sagemaker_model_artifact_path" {
  type        = string
  default     = ".artifacts/sagemaker/churn-model.tar.gz"
  description = "Workspace-relative path to the portable SageMaker model artifact."
}

variable "sagemaker_model_version" {
  type        = string
  default     = "churn_staging_v1"
  description = "Immutable model version used in the SageMaker model and S3 object names."
}

variable "sagemaker_sklearn_image_uri" {
  type        = string
  default     = "replace-with-region-sagemaker-sklearn-image"
  description = "SageMaker sklearn inference image for the portable JSON model; set it explicitly before enabling the endpoint."
}

variable "nat_public_subnet_cidr" {
  type        = string
  default     = "172.31.240.0/20"
  description = "CIDR for the dedicated public subnet hosting the NAT Gateway."
}

variable "vpc_id" {
  type    = string
  default = null
}

variable "vpc_cidr" {
  type    = string
  default = "172.31.0.0/16"
}

variable "private_subnet_ids" {
  type    = list(string)
  default = []
}

variable "db_security_group_id" {
  type    = string
  default = null
}

variable "sagemaker_endpoint_name" {
  type        = string
  default     = ""
  description = "Optional SageMaker Runtime endpoint used by the prediction API."
}

variable "stripe_secret_arn" {
  type        = string
  default     = null
  sensitive   = true
  description = "Secrets Manager ARN containing the Stripe secret key for the API runtime."
}

variable "stripe_webhook_secret_arn" {
  type        = string
  default     = null
  sensitive   = true
  description = "Secrets Manager ARN containing the Stripe webhook signing secret."
}

variable "stripe_price_ids_json" {
  type        = string
  default     = "{}"
  sensitive   = true
  description = "JSON map of application plans to Stripe Price IDs."
}

variable "stripe_success_url" {
  type        = string
  default     = "http://localhost:3000/platform/?billing=success"
  description = "Browser return URL after a successful Stripe Checkout session."
}

variable "stripe_cancel_url" {
  type        = string
  default     = "http://localhost:3000/platform/?billing=cancelled"
  description = "Browser return URL after a cancelled Stripe Checkout session."
}

variable "enable_stripe_billing" {
  type        = bool
  default     = true
  description = "Expose Stripe billing in the runtime; keep false during production infrastructure bootstrap."
}
