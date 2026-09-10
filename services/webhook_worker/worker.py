from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from services.api.app.domain.repositories import SQLAlchemyEventRepository

from .dispatcher import WebhookDispatcher, sleep_until

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WebhookWorker:
    repository: SQLAlchemyEventRepository
    dispatcher: WebhookDispatcher

    def process_message(self, message: dict[str, Any]) -> str:
        delivery_id = str(message["delivery_id"])
        delivery = self.repository.webhook_delivery(delivery_id)
        if delivery is None or delivery.status in {"delivered", "dead_letter"}:
            return delivery.status if delivery else "dead_letter"
        endpoint = self.repository.webhook(delivery.workspace_id, delivery.webhook_id)
        if endpoint is None or not endpoint.enabled:
            self.repository.update_webhook_delivery(
                delivery_id,
                attempt_count=delivery.attempt_count,
                status="dead_letter",
                last_error="webhook endpoint is disabled or missing",
            )
            return "dead_letter"
        sleep_until(delivery.next_attempt_at)
        result = self.dispatcher.deliver(
            url=endpoint.url,
            secret=endpoint.secret,
            event_type=delivery.event_type,
            payload=delivery.payload,
            attempt_count=delivery.attempt_count,
        )
        self.repository.update_webhook_delivery(
            delivery_id,
            attempt_count=result.attempt_count,
            status=result.status,
            next_attempt_at=result.next_attempt_at,
            last_error=result.error,
            delivered_at=datetime.now(UTC) if result.delivered else None,
        )
        return result.status

    def process_sqs_record(self, body: str) -> str:
        return self.process_message(json.loads(body))
