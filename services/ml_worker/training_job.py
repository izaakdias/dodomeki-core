"""Run the churn training contract and optionally register its output.

The training code deliberately stays outside the API Lambda. A scheduled or
managed job can call :func:`run_churn_training`, then persist the returned
registry entry through the control-plane model-version endpoint or repository.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ml.churn.experiments import record_experiment
from ml.churn.metrics import promotion_allowed
from ml.churn.train import train_dataset


def run_churn_training(
    dataset_path: str | Path,
    artifact_dir: str | Path,
    *,
    feature_version: str = "churn_features_v1",
) -> dict[str, Any]:
    """Train, evaluate and emit the immutable registry manifest."""

    metadata = train_dataset(dataset_path, artifact_dir, feature_version=feature_version)
    champion = str(metadata["champion"])
    metrics = dict(metadata["models"][champion])
    artifact_path = Path(artifact_dir).resolve()
    experiment = record_experiment(metadata, artifact_path)
    registry_entry = {
        "model_name": "churn",
        "model_version": metadata["model_version"],
        "status": "challenger",
        "artifact_uri": artifact_path.as_uri(),
        "dataset_version": metadata["dataset_version"],
        "feature_version": metadata["feature_version"],
        "metrics": metrics,
        "promotion_gate": {
            "recall_top_10": metrics.get("recall_top_10", 0.0),
            "eligible_without_champion": promotion_allowed(metrics),
        },
        "experiment": experiment,
    }
    registry_path = artifact_path / "registry.json"
    registry_path.write_text(json.dumps(registry_entry, indent=2), encoding="utf-8")
    return {"metadata": metadata, "registry": registry_entry, "registry_path": str(registry_path)}


def register_result(repository: Any, workspace_id: str, result: dict[str, Any]) -> str:
    """Persist a training result in the control-plane model registry."""

    entry = result["registry"]
    return repository.register_model_version(
        workspace_id,
        entry["model_name"],
        entry["model_version"],
        entry["artifact_uri"],
        entry["dataset_version"],
        entry["feature_version"],
        entry["metrics"],
        status="challenger",
    )


def can_promote(result: dict[str, Any], champion_metrics: dict[str, float] | None = None) -> bool:
    """Apply the MVP gate before a human or promotion service approves a model."""

    return promotion_allowed(result["registry"]["metrics"], champion_metrics)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("artifacts/churn/synthetic.csv"))
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts/churn/model"))
    parser.add_argument("--feature-version", default="churn_features_v1")
    args = parser.parse_args()
    if not args.dataset.exists():
        from ml.churn.synthetic import write_csv

        write_csv(args.dataset, users=10_000)
    print(
        json.dumps(
            run_churn_training(
                args.dataset,
                args.artifacts,
                feature_version=args.feature_version,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
