"""Cognito custom-message and post-confirmation triggers."""

import logging
import os
from typing import Any

from services.cloud.email import EmailDeliveryError, SesEmailClient
from services.cloud.email_templates import render_cognito_message, render_welcome

logger = logging.getLogger(__name__)


def _email_client() -> SesEmailClient | None:
    from_address = os.getenv("EMAIL_FROM_ADDRESS", "").strip()
    if not from_address:
        return None
    return SesEmailClient(
        from_address,
        os.getenv("AWS_REGION", "sa-east-1"),
        reply_to_address=os.getenv("EMAIL_REPLY_TO_ADDRESS", "").strip() or None,
    )


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    trigger_source = str(event.get("triggerSource", ""))
    if trigger_source.startswith("CustomMessage_"):
        request = event.setdefault("request", {})
        response = event.setdefault("response", {})
        subject, html = render_cognito_message(
            trigger_source,
            str(request.get("codeParameter", "{####}")),
            str(request.get("usernameParameter", "")),
        )
        response["emailSubject"] = subject
        response["emailMessage"] = html
        return event

    if trigger_source == "PostConfirmation_ConfirmSignUp":
        attributes = event.get("request", {}).get("userAttributes", {})
        recipient = str(attributes.get("email", "")).strip().lower()
        client = _email_client()
        if recipient and client:
            subject, html, text = render_welcome(os.getenv("APP_BASE_URL", "http://localhost:3000"))
            try:
                client.send_message(recipient, subject=subject, html_body=html, text_body=text)
            except EmailDeliveryError:
                logger.exception("welcome email failed after Cognito confirmation")

    return event
