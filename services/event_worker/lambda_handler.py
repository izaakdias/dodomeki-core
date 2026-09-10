"""AWS Lambda adapter for SQS-triggered event processing."""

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
            worker.process_sqs_record(str(record["body"]))
        except Exception:
            logger.exception("event worker failed for SQS message %s", message_id)
            failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failures}
