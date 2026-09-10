import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote


def _boto3():
    try:
        import boto3
    except ImportError as exc:  # pragma: no cover - exercised only without the cloud extra
        raise RuntimeError("install cloud dependencies with: pip install -e '.[cloud]'") from exc
    return boto3


def _dynamodb_safe(value: Any) -> Any:
    """Convert Python floats to DynamoDB-compatible Decimal values."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: _dynamodb_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_dynamodb_safe(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_dynamodb_safe(item) for item in value)
    return value


def _python_native(value: Any) -> Any:
    """Convert DynamoDB Decimal values back to model-friendly Python numbers."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _python_native(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_python_native(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_python_native(item) for item in value)
    return value


@dataclass(slots=True)
class S3EventLakeWriter:
    """Writes immutable raw event objects using the event-lake partition layout."""

    bucket: str
    region_name: str
    client: Any | None = field(default=None, repr=False)
    kms_key_id: str | None = None

    def _client_or_create(self) -> Any:
        if self.client is None:
            self.client = _boto3().client("s3", region_name=self.region_name)
        return self.client

    @staticmethod
    def object_key(event: Any) -> str:
        timestamp = event.timestamp.astimezone(UTC)
        safe_event_id = quote(str(event.event_id), safe="-_.~")
        return (
            f"workspace_id={quote(str(event.workspace_id), safe='-_.~')}/"
            f"year={timestamp:%Y}/month={timestamp:%m}/day={timestamp:%d}/hour={timestamp:%H}/"
            f"event_id={safe_event_id}.json"
        )

    def write(self, event: Any) -> str:
        key = self.object_key(event)
        body = json.dumps(
            {
                "workspace_id": event.workspace_id,
                "event_id": event.event_id,
                "user_id": event.user_id,
                "event": event.event,
                "timestamp": event.timestamp.astimezone(UTC).isoformat(),
                "properties": event.properties,
            },
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        put_params = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": body,
            "ContentType": "application/json",
            "ServerSideEncryption": "aws:kms" if self.kms_key_id else "AES256",
        }
        if self.kms_key_id:
            put_params["SSEKMSKeyId"] = self.kms_key_id
        self._client_or_create().put_object(**put_params)
        return key

    def delete_workspace(self, workspace_id: str) -> int:
        """Delete every event object for a workspace, including versions."""
        client = self._client_or_create()
        prefix = f"workspace_id={quote(str(workspace_id), safe='-_.~')}/"
        deleted = 0
        key_marker: str | None = None
        version_id_marker: str | None = None
        while True:
            params: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if key_marker:
                params["KeyMarker"] = key_marker
            if version_id_marker:
                params["VersionIdMarker"] = version_id_marker
            page = client.list_object_versions(**params)
            versions = [
                {"Key": item["Key"], "VersionId": item["VersionId"]}
                for item in [*page.get("Versions", []), *page.get("DeleteMarkers", [])]
            ]
            for offset in range(0, len(versions), 1000):
                batch = versions[offset : offset + 1000]
                if batch:
                    client.delete_objects(Bucket=self.bucket, Delete={"Objects": batch, "Quiet": True})
                    deleted += len(batch)
            if not page.get("IsTruncated"):
                break
            key_marker = page.get("NextKeyMarker")
            version_id_marker = page.get("NextVersionIdMarker")
            if not key_marker:
                break
        return deleted


@dataclass(slots=True)
class DynamoDBFeatureStore:
    """Online feature store backed by one DynamoDB table."""

    table_name: str
    region_name: str
    resource: Any | None = field(default=None, repr=False)
    table: Any | None = field(default=None, repr=False)

    def _table_or_create(self) -> Any:
        if self.table is not None:
            return self.table
        if self.resource is None:
            self.resource = _boto3().resource("dynamodb", region_name=self.region_name)
        self.table = self.resource.Table(self.table_name)
        return self.table

    @staticmethod
    def _key(workspace_id: str, user_id: str) -> str:
        return f"{workspace_id}#{user_id}"

    def put_features(
        self,
        workspace_id: str,
        user_id: str,
        features: dict[str, Any],
        feature_version: str = "churn_features_v1",
        updated_at: datetime | None = None,
    ) -> None:
        item = {
            "pk": self._key(workspace_id, user_id),
            "sk": "current",
            "feature_version": feature_version,
            **_dynamodb_safe(features),
            "updated_at": (updated_at or datetime.now(UTC)).astimezone(UTC).isoformat(),
        }
        self._table_or_create().put_item(Item=item)

    def get_features(self, workspace_id: str, user_id: str) -> dict[str, Any] | None:
        response = self._table_or_create().get_item(
            Key={"pk": self._key(workspace_id, user_id), "sk": "current"}
        )
        item = response.get("Item")
        if not item:
            return None
        return _python_native(
            {
                key: value
                for key, value in item.items()
                if key not in {"pk", "sk", "feature_version", "updated_at"}
            }
        )

    def delete_workspace(self, workspace_id: str) -> int:
        """Delete all current feature snapshots owned by a workspace."""
        table = self._table_or_create()
        deleted = 0
        last_key: dict[str, Any] | None = None
        while True:
            # DynamoDB does not support a prefix query on the partition key. The
            # table uses workspace_id#user_id as pk, so Scan is the safe cleanup
            # path for a tenant deletion and is only called during explicit purge.
            params = {
                "FilterExpression": "begins_with(pk, :prefix)",
                "ExpressionAttributeValues": {":prefix": f"{workspace_id}#"},
            }
            if last_key:
                params["ExclusiveStartKey"] = last_key
            page = table.scan(**params)
            for item in page.get("Items", []):
                table.delete_item(Key={"pk": item["pk"], "sk": item["sk"]})
                deleted += 1
            last_key = page.get("LastEvaluatedKey")
            if not last_key:
                break
        return deleted
