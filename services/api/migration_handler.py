"""One-shot Lambda entrypoint for versioned control-plane migrations."""

from __future__ import annotations

import os

from alembic import command
from alembic.config import Config

from .app.config import get_settings
from .app.database_url import resolve_database_url


def handler(event: dict | None, context: object) -> dict[str, str]:
    """Apply all pending Alembic revisions and return the resulting target."""
    del event, context
    settings = get_settings()
    database_url = resolve_database_url(
        settings.database_url,
        settings.database_secret_arn,
        settings.aws_region,
        settings.database_host,
        settings.database_port,
        settings.database_name,
    )
    os.environ["PREDICTIVE_DATABASE_URL"] = database_url
    config = Config("alembic.ini")
    command.upgrade(config, "head")
    return {"status": "migrated", "revision": "head"}
