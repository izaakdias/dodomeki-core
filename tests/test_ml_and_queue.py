import csv
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from ml.churn.drift import feature_drift_report
from ml.churn.experiments import record_experiment
from ml.churn.labels import ChurnLabelConfig, label_prediction
from ml.churn.metrics import DatasetRow, promotion_allowed, temporal_split
from ml.churn.synthetic import FEATURE_COLUMNS, generate_rows, write_csv
from ml.prediction.labels import label_event_window
from ml.ranking.baseline import rank_candidates
from ml.ranking.metrics import average_precision_at_k, ndcg_at_k
from services.api.app.domain.database import Database, EventRecord
from services.api.app.domain.repositories import StoredEvent
from services.api.app.main import webhook_signature
from services.api.app.queue import SQSQueuePublisher
from services.cloud.adapters import DynamoDBFeatureStore, S3EventLakeWriter
from services.cloud.sagemaker import SageMakerChurnScorer
from services.event_worker.worker import EventWorker
from services.ml_worker.retraining_policy import retraining_decision
from services.ml_worker.sagemaker_launcher import launch_training_job
from services.webhook_worker.dispatcher import WebhookDispatcher, backoff_seconds
from services.webhook_worker.security import WebhookURLValidationError, validate_webhook_url


def test_synthetic_dataset_is_reproducible(tmp_path) -> None:
    first = generate_rows(users=25, seed=7)
    second = generate_rows(users=25, seed=7)
    assert first == second
    assert set(FEATURE_COLUMNS).issubset(first[0])
    assert {row["label"] for row in first}.issubset({0, 1})

    path = write_csv(tmp_path / "synthetic.csv", users=10, seed=7)
    with path.open(encoding="utf-8", newline="") as file:
        assert len(list(csv.DictReader(file))) == 10


def test_temporal_split_orders_by_observation_time_and_promotion_gate() -> None:
    rows = [
        DatasetRow("u2", (0.0,), 0, datetime(2026, 1, 2, tzinfo=UTC)),
        DatasetRow("u1", (1.0,), 1, datetime(2026, 1, 1, tzinfo=UTC)),
        DatasetRow("u3", (2.0,), 0, datetime(2026, 1, 3, tzinfo=UTC)),
        DatasetRow("u4", (3.0,), 1, datetime(2026, 1, 4, tzinfo=UTC)),
    ]
    train, test = temporal_split(rows, test_fraction=0.5)
    assert [row.user_id for row in train] == ["u1", "u2"]
    assert [row.user_id for row in test] == ["u3", "u4"]
    assert promotion_allowed({"pr_auc": 0.5, "roc_auc": 0.7, "recall_top_10": 0.4}, None)
    assert not promotion_allowed(
        {"pr_auc": 0.8, "roc_auc": 0.9, "recall_top_10": 0.3},
        {"pr_auc": 0.5, "roc_auc": 0.7, "recall_top_10": 0.4},
    )


def test_experiment_tracking_has_local_auditable_fallback(tmp_path) -> None:
    metadata = {
        "model_name": "churn",
        "champion": "logistic_regression",
        "dataset_version": "sha256_demo",
        "feature_version": "churn_features_v1",
        "models": {"logistic_regression": {"pr_auc": 0.42, "roc_auc": 0.7}},
    }

    result = record_experiment(metadata, tmp_path)

    assert result["backend"] == "local_manifest"
    assert (tmp_path / "experiment-run.json").exists()


def test_retraining_policy_covers_cadence_volume_and_drift() -> None:
    now = datetime(2026, 8, 14, tzinfo=UTC)

    decision = retraining_decision(
        events_since_training=1200,
        outcomes_since_training=12,
        last_trained_at=now - timedelta(days=8),
        now=now,
        drift_detected=True,
    )

    assert decision.due is True
    assert decision.reasons == ("event_volume", "feature_drift", "weekly_cadence")


def test_generic_labels_and_ranking_metrics_are_reusable() -> None:
    generated_at = datetime(2026, 8, 1, tzinfo=UTC)
    label = label_event_window(
        {"prediction_id": "pred_1", "user_id": "u1", "generated_at": generated_at},
        [{"prediction_id": "pred_1", "user_id": "u1", "outcome": "started", "timestamp": datetime(2026, 8, 4, tzinfo=UTC)}],
        now=datetime(2026, 8, 20, tzinfo=UTC),
        positive_event="started",
        window_days=14,
    )
    ranked = rank_candidates(
        {},
        [{"candidate_id": "a", "relevance": 1}, {"candidate_id": "b", "relevance": 0.1}],
        exploration_epsilon=1.0,
        seed="request-1",
    )

    assert label == 1
    assert ranked[0]["rank"] == 1
    assert ndcg_at_k([3, 2, 1], 2) == 1.0
    assert average_precision_at_k([1, 0, 1], 3) == 0.8333333333333333


def test_feature_drift_report_is_stable_for_same_distribution() -> None:
    report = feature_drift_report(
        {"logins_30d": [1, 2, 3, 4]},
        {"logins_30d": [1, 2, 3, 4]},
    )
    assert report["status"] == "stable"
    assert report["features"]["logins_30d"]["status"] == "stable"


def test_labels_wait_for_window_and_match_positive_outcomes() -> None:
    prediction = {
        "prediction_id": "pred_1",
        "user_id": "user_1",
        "generated_at": "2026-01-01T00:00:00+00:00",
    }
    config = ChurnLabelConfig(prediction_window_days=30, positive_event="subscription_cancelled")
    outcomes = [{"prediction_id": "pred_1", "user_id": "user_1", "outcome": "subscription_cancelled", "timestamp": "2026-01-20T00:00:00+00:00"}]
    assert label_prediction(prediction, outcomes, now=datetime(2026, 1, 15, tzinfo=UTC), config=config) is None
    assert label_prediction(prediction, outcomes, now=datetime(2026, 2, 1, tzinfo=UTC), config=config) == 1


def test_webhook_signature_is_stable() -> None:
    assert webhook_signature("secret", b'{"score":0.9}') == (
        "sha256=f8eff11e4d38c2be443219459db2d6cccdb6b4483aae6a7b190307fe7b183008"
    )


def test_webhook_dispatcher_signs_success_and_retries() -> None:
    sent: list[tuple[str, bytes, dict[str, str], float]] = []

    def sender(url, body, headers, timeout):
        sent.append((url, body, headers, timeout))
        return 202

    result = WebhookDispatcher(sender=sender).deliver(
        url="https://customer.test/hook",
        secret="secret",
        event_type="churn.high",
        payload={"score": 0.9},
        attempt_count=0,
    )
    assert result.delivered is True
    assert result.status == "delivered"
    assert sent[0][2]["X-Predictive-Event"] == "churn.high"
    assert sent[0][2]["X-Predictive-Signature"].startswith("sha256=")

    failure = WebhookDispatcher(sender=lambda *_: 503, max_attempts=3).deliver(
        url="https://customer.test/hook",
        secret="secret",
        event_type="churn.high",
        payload={},
        attempt_count=0,
    )
    assert failure.status == "retrying"
    assert failure.next_attempt_at is not None
    terminal = WebhookDispatcher(sender=lambda *_: 503, max_attempts=3).deliver(
        url="https://customer.test/hook",
        secret="secret",
        event_type="churn.high",
        payload={},
        attempt_count=2,
    )
    assert terminal.status == "dead_letter"
    assert backoff_seconds(3) == 20


def test_webhook_destination_validation_blocks_ssrf_targets() -> None:
    assert validate_webhook_url("http://localhost:8080/hook", environment="local")
    assert validate_webhook_url("https://customer.test/hook", environment="production")

    sent: list[str] = []
    blocked = WebhookDispatcher(
        sender=lambda url, *_: sent.append(url) or 202,
        environment="production",
    ).deliver(
        url="https://127.0.0.1/hook",
        secret="secret",
        event_type="churn.high",
        payload={},
        attempt_count=0,
    )
    assert blocked.status == "dead_letter"
    assert sent == []

    for url in ("http://customer.test/hook", "https://127.0.0.1/hook", "https://localhost/hook"):
        try:
            validate_webhook_url(url, environment="production")
        except WebhookURLValidationError:
            pass
        else:  # pragma: no cover - assertion-style branch for a security invariant
            raise AssertionError(f"unsafe webhook URL accepted: {url}")


def test_sagemaker_adapter_normalizes_prediction_contract() -> None:
    class Body:
        def read(self):
            return b'{"score":0.83,"model_version":"churn_v4","reasons":[]}'

    class FakeRuntime:
        def invoke_endpoint(self, **kwargs):
            assert kwargs["EndpointName"] == "churn-endpoint"
            assert b'"days_since_last_activity":11' in kwargs["Body"]
            return {"Body": Body()}

    result = SageMakerChurnScorer("churn-endpoint", "sa-east-1", client=FakeRuntime()).score(
        {"days_since_last_activity": 11}
    )
    assert result.score == 0.83
    assert result.model_version == "churn_v4"


def test_sagemaker_training_launcher_builds_async_job_request() -> None:
    requests: list[dict] = []

    class FakeSageMaker:
        def create_training_job(self, **kwargs):
            requests.append(kwargs)

    result = launch_training_job(
        FakeSageMaker(),
        job_name="predictive-churn-20260814",
        role_arn="arn:aws:iam::123:role/training",
        image_uri="image-uri",
        source_s3_uri="s3://datasets/source.tar.gz",
        input_s3_uri="s3://datasets/train/",
        output_s3_uri="s3://models/training/",
    )

    assert result == "predictive-churn-20260814"
    assert requests[0]["TrainingJobName"] == result
    assert requests[0]["InputDataConfig"][0]["ChannelName"] == "train"
    assert requests[0]["HyperParameters"]["sagemaker_program"] == "train.py"


def test_sqs_publisher_serializes_message(monkeypatch) -> None:
    sent: list[dict] = []

    class FakeSQS:
        def send_message(self, **kwargs):
            sent.append(kwargs)

    class FakeBoto:
        def client(self, *_args, **_kwargs):
            return FakeSQS()

    monkeypatch.setitem(__import__("sys").modules, "boto3", FakeBoto())
    SQSQueuePublisher("queue-url", "sa-east-1").publish({"workspace_id": "ws", "user_id": "u"})
    assert sent[0]["QueueUrl"] == "queue-url"
    assert json.loads(sent[0]["MessageBody"]) == {"workspace_id": "ws", "user_id": "u"}


def test_s3_event_lake_writer_uses_partitioned_key() -> None:
    written: list[dict] = []

    class FakeS3:
        def put_object(self, **kwargs):
            written.append(kwargs)

    event = StoredEvent(
        workspace_id="ws_123",
        event_id="evt/1",
        user_id="usr_1",
        event="login",
        timestamp=datetime(2026, 8, 14, 15, 20, tzinfo=UTC),
        properties={"plan": "pro"},
    )
    writer = S3EventLakeWriter("events-bucket", "sa-east-1", client=FakeS3())

    key = writer.write(event)

    assert key == "workspace_id=ws_123/year=2026/month=08/day=14/hour=15/event_id=evt%2F1.json"
    assert written[0]["Bucket"] == "events-bucket"
    assert written[0]["ServerSideEncryption"] == "AES256"
    assert json.loads(written[0]["Body"]) == {
        "workspace_id": "ws_123",
        "event_id": "evt/1",
        "user_id": "usr_1",
        "event": "login",
        "timestamp": "2026-08-14T15:20:00+00:00",
        "properties": {"plan": "pro"},
    }


def test_s3_event_lake_writer_uses_kms_when_configured() -> None:
    written: list[dict] = []

    class FakeS3:
        def put_object(self, **kwargs):
            written.append(kwargs)

    event = StoredEvent(
        workspace_id="ws_123",
        event_id="evt_2",
        user_id="usr_1",
        event="login",
        timestamp=datetime(2026, 8, 14, 15, 20, tzinfo=UTC),
        properties={},
    )
    writer = S3EventLakeWriter(
        "events-bucket",
        "sa-east-1",
        client=FakeS3(),
        kms_key_id="arn:aws:kms:sa-east-1:ACCOUNT:key/test",
    )

    writer.write(event)

    assert written[0]["ServerSideEncryption"] == "aws:kms"
    assert written[0]["SSEKMSKeyId"].endswith("/test")


def test_s3_event_lake_writer_deletes_all_workspace_versions() -> None:
    deleted: list[dict] = []

    class FakeS3:
        def list_object_versions(self, **_kwargs):
            return {
                "Versions": [{"Key": "workspace_id=ws_123/event.json", "VersionId": "v1"}],
                "DeleteMarkers": [{"Key": "workspace_id=ws_123/event.json", "VersionId": "d1"}],
                "IsTruncated": False,
            }

        def delete_objects(self, **kwargs):
            deleted.append(kwargs)

    writer = S3EventLakeWriter("events-bucket", "sa-east-1", client=FakeS3())

    assert writer.delete_workspace("ws_123") == 2
    assert deleted[0]["Delete"]["Objects"] == [
        {"Key": "workspace_id=ws_123/event.json", "VersionId": "v1"},
        {"Key": "workspace_id=ws_123/event.json", "VersionId": "d1"},
    ]


def test_dynamodb_feature_store_round_trips_features() -> None:
    class FakeTable:
        def __init__(self):
            self.item = None

        def put_item(self, **kwargs):
            self.item = kwargs["Item"]

        def get_item(self, **_kwargs):
            return {"Item": self.item} if self.item else {}

    store = DynamoDBFeatureStore("features-table", "sa-east-1", table=FakeTable())
    store.put_features("ws_123", "usr_1", {"logins_30d": 4.0})

    assert store.get_features("ws_123", "usr_1") == {"logins_30d": 4.0}


def test_dynamodb_feature_store_converts_float_values_for_aws() -> None:
    class FakeTable:
        def __init__(self):
            self.item = None

        def put_item(self, **kwargs):
            self.item = kwargs["Item"]

    table = FakeTable()
    store = DynamoDBFeatureStore("features-table", "sa-east-1", table=table)
    store.put_features("ws_123", "usr_1", {"usage_change_30d": -0.125, "nested": {"score": 0.5}})

    assert table.item["usage_change_30d"] == Decimal("-0.125")
    assert table.item["nested"]["score"] == Decimal("0.5")


def test_dynamodb_feature_store_normalizes_decimal_values_on_read() -> None:
    class FakeTable:
        def put_item(self, **kwargs):
            self.item = kwargs["Item"]

        def get_item(self, **_kwargs):
            return {"Item": {"pk": "ws_123#usr_1", "sk": "current", "score": Decimal("0.5")}}

    store = DynamoDBFeatureStore("features-table", "sa-east-1", table=FakeTable())

    assert store.get_features("ws_123", "usr_1") == {"score": 0.5}


def test_dynamodb_feature_store_deletes_workspace_snapshots() -> None:
    deleted: list[dict] = []

    class FakeTable:
        def scan(self, **_kwargs):
            return {"Items": [{"pk": "ws_123#usr_1", "sk": "current"}]}

        def delete_item(self, **kwargs):
            deleted.append(kwargs)

    store = DynamoDBFeatureStore("features-table", "sa-east-1", table=FakeTable())

    assert store.delete_workspace("ws_123") == 1
    assert deleted == [{"Key": {"pk": "ws_123#usr_1", "sk": "current"}}]


def test_event_worker_writes_cloud_sinks_and_marks_event_processed(tmp_path) -> None:
    database = Database(f"sqlite:///{tmp_path / 'worker.db'}")
    from services.api.app.domain.repositories import SQLAlchemyEventRepository

    repository = SQLAlchemyEventRepository(database)
    event = StoredEvent(
        workspace_id="ws_123",
        event_id="evt_1",
        user_id="usr_1",
        event="login",
        timestamp=datetime.now(UTC),
        properties={},
    )
    assert repository.insert_event(event) is True

    class FakeLake:
        def __init__(self):
            self.events = []

        def write(self, value):
            self.events.append(value.event_id)

    class FakeFeatureStore:
        def __init__(self):
            self.features = []

        def put_features(self, workspace_id, user_id, features):
            self.features.append((workspace_id, user_id, features))

    lake = FakeLake()
    feature_store = FakeFeatureStore()
    worker = EventWorker(repository, lake, feature_store)

    worker.process_message({"workspace_id": "ws_123", "event_id": "evt_1", "user_id": "usr_1"})
    worker.process_message({"workspace_id": "ws_123", "event_id": "evt_1", "user_id": "usr_1"})

    assert lake.events == ["evt_1"]
    assert feature_store.features[0][0:2] == ("ws_123", "usr_1")
    with database.Session() as session:
        assert session.scalar(
            select(EventRecord.processed).where(EventRecord.event_id == "evt_1")
        ) is True
