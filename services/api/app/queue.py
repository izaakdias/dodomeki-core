import json
from dataclasses import dataclass
from typing import Any, Protocol


class EventQueue(Protocol):
    def publish(self, message: dict[str, Any]) -> None: ...


@dataclass(slots=True)
class SQSQueuePublisher:
    queue_url: str
    region_name: str

    def publish(self, message: dict[str, Any]) -> None:
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError("install cloud dependencies with: pip install -e '.[cloud]'") from exc
        boto3.client("sqs", region_name=self.region_name).send_message(
            QueueUrl=self.queue_url,
            MessageBody=json.dumps(message),
        )


@dataclass(slots=True)
class WebhookQueuePublisher(SQSQueuePublisher):
    """Named publisher keeps webhook queue wiring explicit at call sites."""
