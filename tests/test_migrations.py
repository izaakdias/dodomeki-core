from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from services.api.app.domain.database import Database
from services.api.app.domain.repositories import SQLAlchemyEventRepository, StoredEvent


def test_repository_does_not_create_schema_when_auto_create_is_disabled(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'runtime.db'}")

    SQLAlchemyEventRepository(database, auto_create=False)

    assert inspect(database.engine).get_table_names() == []


def test_event_and_usage_writes_are_idempotent_and_atomic_on_sqlite(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'idempotency.db'}")
    repository = SQLAlchemyEventRepository(database)
    event = StoredEvent(
        workspace_id="ws_atomic",
        event_id="evt_atomic",
        user_id="user_atomic",
        event="login",
        timestamp=datetime.now(UTC),
        properties={},
    )

    assert repository.insert_event(event) is True
    assert repository.insert_event(event) is False
    repository.increment_usage("ws_atomic", events=2)
    repository.increment_usage("ws_atomic", events=3, predictions=4)

    assert repository.usage("ws_atomic") == {"events": 5, "predictions": 4}


def test_api_key_usage_migration_repairs_legacy_schema(tmp_path: Path) -> None:
    database_path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{database_path}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE api_keys ("
                "id VARCHAR(36) PRIMARY KEY, "
                "workspace_id VARCHAR(128) NOT NULL, "
                "name VARCHAR(256) NOT NULL, "
                "prefix VARCHAR(32) NOT NULL, "
                "key_hash VARCHAR(128) NOT NULL, "
                "revoked BOOLEAN NOT NULL DEFAULT 0, "
                "created_at DATETIME NOT NULL"
                ")"
            )
        )

    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    command.stamp(config, "20260814_0001")
    command.upgrade(config, "head")

    columns = {column["name"] for column in inspect(engine).get_columns("api_keys")}
    assert "last_used_at" in columns
