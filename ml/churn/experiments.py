"""Experiment tracking adapter with an MLflow backend and local fallback.

MLflow remains optional for the lightweight API and Lambda packages. Training
jobs can install the ``mlops`` extra to publish the same manifest to a remote
tracking server; local and CI runs still produce an auditable JSON run record.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def record_experiment(
    metadata: dict[str, Any],
    artifact_dir: str | Path,
    *,
    tracking_uri: str | None = None,
) -> dict[str, Any]:
    """Record a training run and return a stable reference for the registry."""

    artifact_path = Path(artifact_dir)
    champion = str(metadata["champion"])
    metrics = dict(metadata["models"][champion])
    params = {
        "model_name": metadata.get("model_name", "churn"),
        "champion": champion,
        "dataset_version": metadata.get("dataset_version", "unknown"),
        "feature_version": metadata.get("feature_version", "unknown"),
        "split_strategy": metadata.get("split_strategy", "temporal"),
    }

    try:
        import mlflow

        if tracking_uri:
            mlflow.set_tracking_uri(tracking_uri)
        with mlflow.start_run(run_name=f"{params['model_name']}-{champion}") as run:
            mlflow.log_params(params)
            mlflow.log_metrics({key: float(value) for key, value in metrics.items() if isinstance(value, (int, float))})
            if artifact_path.exists():
                mlflow.log_artifacts(str(artifact_path))
            return {
                "backend": "mlflow",
                "run_id": run.info.run_id,
                "tracking_uri": mlflow.get_tracking_uri(),
            }
    except ImportError:
        pass

    run = {
        "backend": "local_manifest",
        "run_id": f"local_{metadata.get('dataset_version', 'unknown')}_{champion}",
        "created_at": datetime.now(UTC).isoformat(),
        "params": params,
        "metrics": metrics,
    }
    (artifact_path / "experiment-run.json").write_text(json.dumps(run, indent=2), encoding="utf-8")
    return {key: run[key] for key in ("backend", "run_id")}
