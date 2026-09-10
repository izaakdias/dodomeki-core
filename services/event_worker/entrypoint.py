"""Production-style SQS worker entrypoint.

The same entrypoint works locally with SQLite and in staging with PostgreSQL/RDS,
S3 and DynamoDB selected through environment variables.
"""

from services.api.app.config import Settings, get_settings
from services.api.app.database_url import resolve_database_url
from services.api.app.domain.database import Database
from services.api.app.domain.repositories import SQLAlchemyEventRepository
from services.cloud.adapters import DynamoDBFeatureStore, S3EventLakeWriter

from .worker import EventWorker, run_sqs


def build_worker(settings: Settings | None = None) -> tuple[EventWorker, str]:
    settings = settings or get_settings()
    if not settings.event_queue_url:
        raise RuntimeError("EVENT_QUEUE_URL must be configured for the event worker")
    repository = SQLAlchemyEventRepository(
        Database(
            resolve_database_url(
                settings.database_url,
                settings.database_secret_arn,
                settings.aws_region,
                settings.database_host,
                settings.database_port,
                settings.database_name,
            )
        ),
        auto_create=settings.environment in {"local", "development", "ci"},
    )
    event_lake = (
        S3EventLakeWriter(
            settings.events_bucket,
            settings.aws_region,
            kms_key_id=settings.events_kms_key_id,
        )
        if settings.events_bucket
        else None
    )
    feature_store = (
        DynamoDBFeatureStore(settings.features_table_name, settings.aws_region)
        if settings.features_table_name
        else None
    )
    return EventWorker(repository, event_lake, feature_store), settings.event_queue_url


def main() -> None:
    settings = get_settings()
    worker, queue_url = build_worker(settings)
    run_sqs(worker, queue_url, settings.aws_region)


if __name__ == "__main__":
    main()
