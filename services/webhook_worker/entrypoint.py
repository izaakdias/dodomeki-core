from services.api.app.config import Settings, get_settings
from services.api.app.database_url import resolve_database_url
from services.api.app.domain.database import Database
from services.api.app.domain.repositories import SQLAlchemyEventRepository

from .dispatcher import WebhookDispatcher
from .worker import WebhookWorker


def build_worker(settings: Settings | None = None) -> tuple[WebhookWorker, str]:
    settings = settings or get_settings()
    if not settings.webhook_queue_url:
        raise RuntimeError("WEBHOOK_QUEUE_URL must be configured for the webhook worker")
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
    return WebhookWorker(
        repository,
        WebhookDispatcher(environment=settings.environment),
    ), settings.webhook_queue_url
