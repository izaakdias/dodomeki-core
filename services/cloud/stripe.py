"""Small Stripe REST adapter with webhook signature verification.

The API deliberately uses Stripe's HTTP contract instead of importing the full
Stripe SDK into Lambda packages. Secrets are supplied at runtime through
environment variables or Secrets Manager.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class StripeError(RuntimeError):
    """A Stripe API request or response could not be completed."""


def verify_webhook_signature(
    payload: bytes,
    signature_header: str | None,
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Verify Stripe's timestamped HMAC-SHA256 webhook signature."""

    if not signature_header:
        return False
    values: dict[str, list[str]] = {}
    for item in signature_header.split(","):
        key, separator, value = item.partition("=")
        if separator:
            values.setdefault(key, []).append(value)
    timestamps = values.get("t", [])
    signatures = values.get("v1", [])
    if not timestamps or not signatures:
        return False
    try:
        timestamp = int(timestamps[0])
    except ValueError:
        return False
    current_time = time.time() if now is None else now
    if abs(current_time - timestamp) > tolerance_seconds:
        return False
    signed_payload = f"{timestamp}.".encode("ascii") + payload
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, candidate) for candidate in signatures)


def unix_datetime(value: Any, fallback: datetime | None = None) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OSError):
        return fallback or datetime.now(UTC)


class StripeClient:
    def __init__(self, secret_key: str, *, base_url: str = "https://api.stripe.com/v1") -> None:
        if not secret_key:
            raise ValueError("Stripe secret key is required")
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")

    def _post(self, path: str, fields: dict[str, Any], *, idempotency_key: str | None = None) -> dict[str, Any]:
        body = urlencode({key: str(value) for key, value in fields.items() if value is not None}).encode()
        headers = {
            "Authorization": f"Bearer {self.secret_key}",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "dodomeki-billing/1.0",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        request = Request(
            f"{self.base_url}/{path.lstrip('/')}",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            detail = "Stripe request failed"
            if isinstance(exc, HTTPError):
                try:
                    error_payload = json.loads(exc.read().decode("utf-8"))
                    detail = str(error_payload.get("error", {}).get("message", detail))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
            raise StripeError(detail) from exc
        if not isinstance(payload, dict):
            raise StripeError("Stripe returned an invalid response")
        return payload

    def create_customer(self, *, workspace_id: str) -> dict[str, Any]:
        return self._post(
            "customers",
            {"metadata[workspace_id]": workspace_id},
            idempotency_key=f"customer:{workspace_id}",
        )

    def create_checkout_session(
        self,
        *,
        workspace_id: str,
        customer_id: str,
        price_id: str,
        plan: str,
        success_url: str,
        cancel_url: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return self._post(
            "checkout/sessions",
            {
                "mode": "subscription",
                "customer": customer_id,
                "client_reference_id": workspace_id,
                "line_items[0][price]": price_id,
                "line_items[0][quantity]": 1,
                "success_url": success_url,
                "cancel_url": cancel_url,
                "metadata[workspace_id]": workspace_id,
                "metadata[plan]": plan,
                "subscription_data[metadata][workspace_id]": workspace_id,
                "subscription_data[metadata][plan]": plan,
            },
            idempotency_key=idempotency_key,
        )

    def create_portal_session(self, *, customer_id: str, return_url: str) -> dict[str, Any]:
        return self._post("billing_portal/sessions", {"customer": customer_id, "return_url": return_url})
