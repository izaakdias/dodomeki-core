from fastapi import Header, HTTPException, Request, status

from .config import get_settings
from .database_url import resolve_database_url
from .domain.database import Database
from .domain.repositories import SQLAlchemyEventRepository

settings = get_settings()
control_repository = SQLAlchemyEventRepository(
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


def workspace_from_api_key(x_api_key: str | None = Header(default=None)) -> str:
    if not x_api_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing api key")
    if settings.environment == "local" and x_api_key == settings.dev_api_key:
        return settings.default_workspace_id
    workspace_id = control_repository.workspace_for_api_key(x_api_key)
    if not workspace_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid api key")
    return workspace_id


def admin_user_id(
    request: Request,
    x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    x_user_id: str | None = Header(default=None, alias="X-User-ID"),
) -> str:
    if settings.environment == "local" and x_admin_key == settings.dev_api_key:
        return x_user_id or "dev_user"

    # API Gateway HTTP API JWT authorizers expose verified claims to Mangum in aws.event.
    # The route itself is protected by the Cognito authorizer in Terraform.
    event = request.scope.get("aws.event", {})
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    user_id = claims.get("sub") or claims.get("username") or claims.get("email")
    if settings.environment != "local" and user_id:
        return str(user_id)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="admin authentication requires Cognito in non-local environments",
    )
