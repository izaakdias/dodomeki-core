import json
from dataclasses import dataclass
from typing import Any

from ml.churn.features import build_features
from services.api.app.domain.repositories import SQLAlchemyEventRepository
from services.cloud.adapters import DynamoDBFeatureStore, S3EventLakeWriter


@dataclass(slots=True)
class EventWorker:
    repository: SQLAlchemyEventRepository
    event_lake: S3EventLakeWriter | None = None
    feature_store: DynamoDBFeatureStore | None = None

    def process_message(self, message: dict[str, Any]) -> None:
        workspace_id = str(message["workspace_id"])
        user_id = str(message["user_id"])
        event_id = str(message["event_id"])
        event = self.repository.event_by_id(workspace_id, event_id)
        if event is None or self.repository.event_processed(workspace_id, event_id):
            return
        if self.event_lake:
            self.event_lake.write(event)
        events = self.repository.user_events(workspace_id, user_id)
        traits = self.repository.user_traits(workspace_id, user_id)
        features = build_features(events, traits)
        self.repository.save_features(workspace_id, user_id, features)
        if self.feature_store:
            self.feature_store.put_features(workspace_id, user_id, features)
        self.repository.mark_event_processed(workspace_id, event.event_id)

    def process_sqs_record(self, body: str) -> None:
        self.process_message(json.loads(body))


def run_sqs(worker: EventWorker, queue_url: str, region_name: str = "sa-east-1") -> None:
    """Long-poll SQS and delete only messages processed successfully."""
    try:
        import boto3
    except ImportError as exc:
        raise RuntimeError("install cloud dependencies with: pip install -e '.[cloud]'") from exc

    client = boto3.client("sqs", region_name=region_name)
    while True:
        response = client.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=20,
            VisibilityTimeout=180,
        )
        for message in response.get("Messages", []):
            worker.process_sqs_record(message["Body"])
            client.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
