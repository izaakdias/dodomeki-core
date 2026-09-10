"""AWS Lambda adapter for webhook delivery messages."""

import json
import logging
from typing import Any

from .entrypoint import build_worker

logger = logging.getLogger(__name__)
worker, _queue_url = build_worker()


def handler(event: dict[str, Any], _context: Any) -> dict[str, list[dict[str, str]]]:
    failures: list[dict[str, str]] = []
    for record in event.get("Records", []):
        message_id = str(record.get("messageId", "unknown"))
        try:
            body = str(record["body"])
            status = worker.process_sqs_record(body)
            if status == "retrying":
                _requeue(body)
        except Exception:
            logger.exception("webhook worker failed for SQS message %s", message_id)
            failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failures}


def _requeue(body: str) -> None:
    """Schedule the next attempt while deleting the current SQS message."""
    import boto3

    if not _queue_url:
        raise RuntimeError("WEBHOOK_QUEUE_URL must be configured")
    delivery_id = str(json.loads(body)["delivery_id"])
    delivery = worker.repository.webhook_delivery(delivery_id)
    if delivery is None:
        return
    delay = min(900, 5 * (2 ** max(0, delivery.attempt_count - 1)))
    boto3.client("sqs").send_message(
        QueueUrl=_queue_url,
        MessageBody=body,
        DelaySeconds=delay,
    )
