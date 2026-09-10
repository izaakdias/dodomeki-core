"""Transactional email adapter backed by Amazon SES v2."""

from dataclasses import dataclass, field
from typing import Any

from services.cloud.email_templates import render_waitlist_confirmation


class EmailDeliveryError(RuntimeError):
    """Raised when SES cannot accept a message for delivery."""


@dataclass(slots=True)
class SesEmailClient:
    from_address: str
    region_name: str
    reply_to_address: str | None = None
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
        self.client = boto3.client("sesv2", region_name=self.region_name)
        return self.client

    def send_waitlist_confirmation(self, recipient: str) -> None:
        subject, html_body, text_body = render_waitlist_confirmation()
        self.send_message(recipient, subject=subject, html_body=html_body, text_body=text_body)

    def send_message(self, recipient: str, *, subject: str, html_body: str, text_body: str) -> None:
        client = self._client_or_create()
        kwargs: dict[str, Any] = {
            "FromEmailAddress": self.from_address,
            "Destination": {"ToAddresses": [recipient]},
            "Content": {
                "Simple": {
                    "Subject": {
                        "Data": subject,
                        "Charset": "UTF-8",
                    },
                    "Body": {
                        "Text": {
                            "Data": text_body,
                            "Charset": "UTF-8",
                        },
                        "Html": {
                            "Data": html_body,
                            "Charset": "UTF-8",
                        },
                    },
                }
            },
        }
        if self.reply_to_address:
            kwargs["ReplyToAddresses"] = [self.reply_to_address]

        try:
            client.send_email(**kwargs)
        except Exception as exc:
            if self.client_error is not None and isinstance(exc, self.client_error):
                error = exc.response.get("Error", {})
                raise EmailDeliveryError(
                    str(error.get("Code", "SESError")),
                    str(error.get("Message", "SES could not accept the message")),
                ) from exc
            raise EmailDeliveryError("SESError", "SES could not accept the message") from exc
