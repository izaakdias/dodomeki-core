from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .security import WebhookURLValidationError, validate_webhook_url


class WebhookDeliveryError(RuntimeError):
    """A delivery failed and can be retried."""


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    delivered: bool
    attempt_count: int
    status: str
    next_attempt_at: datetime | None
    error: str | None = None


def backoff_seconds(attempt_count: int, base: int = 5, maximum: int = 3600) -> int:
    return min(maximum, base * (2 ** max(0, attempt_count - 1)))


def _http_send(url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
    request = Request(url, data=body, headers=headers, method="POST")
    class _NoRedirectHandler(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
            return None

    opener = build_opener(_NoRedirectHandler)
    with opener.open(request, timeout=timeout) as response:
        return int(response.status)


def _signature(secret: str, payload: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class WebhookDispatcher:
    def __init__(
        self,
        sender: Callable[[str, bytes, dict[str, str], float], int] = _http_send,
        max_attempts: int = 5,
        timeout_seconds: float = 8.0,
        environment: str = "local",
    ) -> None:
        self.sender = sender
        self.max_attempts = max_attempts
        self.timeout_seconds = timeout_seconds
        self.environment = environment

    def deliver(
        self,
        *,
        url: str,
        secret: str,
        event_type: str,
        payload: dict,
        attempt_count: int,
    ) -> DeliveryResult:
        next_attempt = attempt_count + 1
        try:
            validate_webhook_url(
                url,
                environment=self.environment,
                resolve_dns=self.environment != "local",
            )
        except WebhookURLValidationError as exc:
            return DeliveryResult(False, next_attempt, "dead_letter", None, str(exc))
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        now = datetime.now(UTC)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "predictive-webhook/1.0",
            "X-Predictive-Event": event_type,
            "X-Predictive-Signature": _signature(secret, body),
        }
        try:
            response_status = self.sender(url, body, headers, self.timeout_seconds)
            if 200 <= response_status < 300:
                return DeliveryResult(True, next_attempt, "delivered", None)
            raise WebhookDeliveryError(f"HTTP {response_status}")
        except (HTTPError, URLError, TimeoutError, OSError, WebhookDeliveryError) as exc:
            if next_attempt >= self.max_attempts:
                return DeliveryResult(False, next_attempt, "dead_letter", None, str(exc))
            return DeliveryResult(
                False,
                next_attempt,
                "retrying",
                now + timedelta(seconds=backoff_seconds(next_attempt)),
                str(exc),
            )


def sleep_until(target: datetime | None) -> None:
    if target is None:
        return
    delay = (target - datetime.now(UTC)).total_seconds()
    if delay > 0:
        time.sleep(delay)
