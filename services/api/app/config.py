from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    environment: str = "local"
    api_title: str = "Predictive API"
    dev_api_key: str = "dev_workspace_key"
    default_workspace_id: str = "workspace_dev"
    event_retention_days: int = 30
    database_url: str = "sqlite:///./predictive.db"
    event_payload_limit_bytes: int = 16_384
    max_batch_events: int = 100
    min_training_positive_outcomes: int = 50
    min_training_negative_outcomes: int = 50
    aws_region: str = "sa-east-1"
    event_queue_url: str | None = None
    webhook_queue_url: str | None = None
    events_bucket: str | None = None
    events_kms_key_id: str | None = None
    features_table_name: str | None = None
    database_secret_arn: str | None = None
    database_host: str | None = None
    database_port: int = 5432
    database_name: str = "predictive"
    cognito_client_id: str | None = None
    email_from_address: str | None = None
    email_reply_to_address: str | None = None
    auth_signup_mode: str = "open"
    auth_signup_allowed_emails: str = ""
    sagemaker_endpoint_name: str | None = None
    sagemaker_model_version: str | None = None
    stripe_secret_key: str | None = None
    stripe_secret_arn: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_webhook_secret_arn: str | None = None
    stripe_price_ids_json: str = "{}"
    stripe_success_url: str = "http://localhost:3000/platform/?billing=success"
    stripe_cancel_url: str = "http://localhost:3000/platform/?billing=cancelled"
    stripe_billing_enabled: bool = True
    cors_allowed_origins: str = "http://127.0.0.1:3000,http://localhost:3000"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
