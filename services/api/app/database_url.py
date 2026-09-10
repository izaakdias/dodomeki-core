"""Resolve the application database URL from an optional RDS-managed secret."""

import json
from urllib.parse import quote


def resolve_database_url(
    database_url: str,
    secret_arn: str | None = None,
    region_name: str = "sa-east-1",
    database_host: str | None = None,
    database_port: int = 5432,
    database_name: str = "predictive",
) -> str:
    """Return a SQLAlchemy URL, resolving an RDS secret only when configured."""
    if not secret_arn:
        return database_url

    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("install cloud dependencies with: pip install -e '.[cloud]'") from exc

    response = boto3.client("secretsmanager", region_name=region_name).get_secret_value(
        SecretId=secret_arn
    )
    secret_string = response.get("SecretString")
    if not secret_string:
        raise RuntimeError("RDS database secret does not contain SecretString")
    secret = json.loads(secret_string)
    if secret.get("url"):
        return str(secret["url"])

    username = quote(str(secret["username"]), safe="")
    password = quote(str(secret["password"]), safe="")
    host = str(secret.get("host") or database_host or "")
    if not host:
        raise RuntimeError("RDS database secret requires DATABASE_HOST to be configured")
    port = int(secret.get("port", database_port))
    database = str(secret.get("dbname", database_name))
    return f"postgresql+psycopg://{username}:{password}@{host}:{port}/{database}"
