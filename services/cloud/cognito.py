"""Small Cognito client adapter used by the public auth endpoints."""

from dataclasses import dataclass, field
from typing import Any


class CognitoAuthError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class CognitoAuthClient:
    client_id: str
    region_name: str
    client: Any | None = field(default=None, repr=False)
    client_error: Any | None = field(default=None, init=False, repr=False)

    def _client_or_create(self) -> Any:
        try:
            from botocore.exceptions import ClientError
        except ImportError as exc:  # pragma: no cover - only without cloud dependencies
            raise RuntimeError("install cloud dependencies with: pip install -e '.[cloud]'") from exc

        self.client_error = ClientError
        if self.client is not None:
            return self.client
        try:
            import boto3
        except ImportError as exc:  # pragma: no cover - only without cloud dependencies
            raise RuntimeError("install cloud dependencies with: pip install -e '.[cloud]'") from exc
        self.client = boto3.client("cognito-idp", region_name=self.region_name)
        return self.client

    def _call(self, method: str, **kwargs: Any) -> dict[str, Any]:
        client = self._client_or_create()
        try:
            return dict(getattr(client, method)(**kwargs))
        except Exception as exc:
            if self.client_error is None or not isinstance(exc, self.client_error):
                raise
            error = exc.response.get("Error", {})
            raise CognitoAuthError(
                str(error.get("Code", "CognitoError")),
                str(error.get("Message", "Cognito request failed")),
            ) from exc

    def sign_up(self, email: str, password: str) -> dict[str, Any]:
        response = self._call(
            "sign_up",
            ClientId=self.client_id,
            Username=email,
            Password=password,
            UserAttributes=[{"Name": "email", "Value": email}],
        )
        return {
            "user_sub": response.get("UserSub"),
            "confirmed": bool(response.get("UserConfirmed", False)),
            "code_delivery": response.get("CodeDeliveryDetails"),
        }

    def confirm_sign_up(self, email: str, code: str) -> None:
        self._call(
            "confirm_sign_up",
            ClientId=self.client_id,
            Username=email,
            ConfirmationCode=code,
        )

    def login(self, email: str, password: str) -> dict[str, Any]:
        response = self._call(
            "initiate_auth",
            ClientId=self.client_id,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
        return self._auth_response(response)

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        response = self._call(
            "initiate_auth",
            ClientId=self.client_id,
            AuthFlow="REFRESH_TOKEN_AUTH",
            AuthParameters={"REFRESH_TOKEN": refresh_token},
        )
        return self._auth_response(response)

    def forgot_password(self, email: str) -> dict[str, Any]:
        response = self._call(
            "forgot_password",
            ClientId=self.client_id,
            Username=email,
        )
        return {"code_delivery": response.get("CodeDeliveryDetails")}

    def confirm_forgot_password(self, email: str, code: str, password: str) -> None:
        self._call(
            "confirm_forgot_password",
            ClientId=self.client_id,
            Username=email,
            ConfirmationCode=code,
            Password=password,
        )

    @staticmethod
    def _auth_response(response: dict[str, Any]) -> dict[str, Any]:
        result = response.get("AuthenticationResult") or {}
        return {
            "access_token": result.get("AccessToken"),
            "id_token": result.get("IdToken"),
            "refresh_token": result.get("RefreshToken"),
            "expires_in": result.get("ExpiresIn"),
            "token_type": result.get("TokenType"),
            "challenge": response.get("ChallengeName"),
            "session": response.get("Session"),
        }
