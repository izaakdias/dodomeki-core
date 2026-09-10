"""Compact raw JSON event objects into partitioned Parquet datasets."""

from __future__ import annotations

import argparse
import io
import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any


def compact_event_objects(
    client: Any,
    *,
    source_bucket: str,
    destination_bucket: str,
    prefix: str = "",
) -> list[str]:
    """Read raw JSON objects and write deterministic hourly Parquet partitions."""

    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:  # pragma: no cover - exercised in the data job image
        raise RuntimeError("install the data extra with: pip install -e '.[data]'") from exc

    rows_by_partition: dict[str, list[dict[str, Any]]] = defaultdict(list)
    continuation: str | None = None
    while True:
        params: dict[str, Any] = {"Bucket": source_bucket, "Prefix": prefix}
        if continuation:
            params["ContinuationToken"] = continuation
        page = client.list_objects_v2(**params)
        for item in page.get("Contents", []):
            response = client.get_object(Bucket=source_bucket, Key=item["Key"])
            row = json.loads(response["Body"].read())
            timestamp = datetime.fromisoformat(row["timestamp"]).astimezone(UTC)
            partition = (
                f"workspace_id={row['workspace_id']}/year={timestamp:%Y}/month={timestamp:%m}/"
                f"day={timestamp:%d}/hour={timestamp:%H}/events.parquet"
            )
            rows_by_partition[partition].append(row)
        if not page.get("IsTruncated"):
            break
        continuation = page.get("NextContinuationToken")
        if not continuation:
            break

    written: list[str] = []
    for key, rows in sorted(rows_by_partition.items()):
        table = pa.Table.from_pylist(rows)
        buffer = io.BytesIO()
        pq.write_table(table, buffer, compression="snappy")
        client.put_object(
            Bucket=destination_bucket,
            Key=key,
            Body=buffer.getvalue(),
            ContentType="application/vnd.apache.parquet",
            ServerSideEncryption="AES256",
        )
        written.append(key)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-bucket", required=True)
    parser.add_argument("--destination-bucket", required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--region", default="sa-east-1")
    args = parser.parse_args()
    import boto3

    written = compact_event_objects(
        boto3.client("s3", region_name=args.region),
        source_bucket=args.source_bucket,
        destination_bucket=args.destination_bucket,
        prefix=args.prefix,
    )
    print(json.dumps({"partitions_written": written}, indent=2))


if __name__ == "__main__":
    main()
