"""Train and evaluate churn classifiers on a versioned temporal dataset."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import pickle
from datetime import datetime
from pathlib import Path
from typing import Any

from .metrics import (
    DatasetQualityError,
    DatasetRow,
    evaluate_binary_model,
    temporal_split,
    validate_label_coverage,
)
from .synthetic import FEATURE_COLUMNS, write_csv

logger = logging.getLogger(__name__)


def _load_rows(path: str | Path) -> list[DatasetRow]:
    with Path(path).open(encoding="utf-8", newline="") as file:
        source_rows = list(csv.DictReader(file))
    rows = [
        DatasetRow(
            user_id=str(row["user_id"]),
            features=tuple(float(row[column]) for column in FEATURE_COLUMNS),
            label=int(row["label"]),
            observed_at=datetime.fromisoformat(str(row["observed_at"])),
        )
        for row in source_rows
    ]
    if not rows:
        raise DatasetQualityError("dataset is empty")
    return rows


def _dataset_version(path: str | Path) -> str:
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return f"sha256_{digest[:16]}"


def _model_set() -> dict[str, Any]:
    try:
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise RuntimeError("install ML dependencies with: pip install -e '.[ml]'") from exc

    models: dict[str, Any] = {
        "logistic_regression": make_pipeline(StandardScaler(), LogisticRegression(max_iter=500))
    }
    try:
        from xgboost import XGBClassifier

        models["xgboost"] = XGBClassifier(
            n_estimators=150,
            max_depth=4,
            learning_rate=0.08,
            subsample=0.9,
            colsample_bytree=0.9,
            eval_metric="logloss",
            random_state=42,
        )
    except Exception as exc:  # noqa: BLE001 - optional native dependency
        logger.debug("xgboost unavailable; using logistic regression only: %s", exc)
    return models


def train_dataset(
    dataset_path: str | Path,
    artifact_dir: str | Path,
    feature_version: str = "churn_features_v1",
    test_fraction: float = 0.2,
) -> dict[str, Any]:
    rows = _load_rows(dataset_path)
    label_counts = validate_label_coverage(rows)
    train_rows, test_rows = temporal_split(rows, test_fraction=test_fraction)
    train_label_counts = validate_label_coverage(train_rows)
    test_label_counts = validate_label_coverage(test_rows)
    x_train = [row.features for row in train_rows]
    y_train = [row.label for row in train_rows]
    x_test = [row.features for row in test_rows]
    y_test = [row.label for row in test_rows]

    output_dir = Path(artifact_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    for name, model in _model_set().items():
        model.fit(x_train, y_train)
        results[name] = {
            **evaluate_binary_model(model, x_test, y_test),
            "train_rows": len(train_rows),
            "test_rows": len(test_rows),
            "feature_columns": FEATURE_COLUMNS,
        }
        with (output_dir / f"{name}.pkl").open("wb") as file:
            pickle.dump(model, file)

    champion = max(
        results,
        key=lambda name: (
            results[name]["pr_auc"],
            results[name]["roc_auc"],
            results[name]["recall_top_10"],
        ),
    )
    dataset_version = _dataset_version(dataset_path)
    model_version = f"churn_{dataset_version}_{champion}"
    metadata = {
        "model_name": "churn",
        "model_version": model_version,
        "champion": champion,
        "models": results,
        "dataset": str(dataset_path),
        "dataset_version": dataset_version,
        "feature_version": feature_version,
        "split_strategy": "temporal",
        "split_cutoff": train_rows[-1].observed_at.isoformat(),
        "label_counts": label_counts,
        "train_label_counts": train_label_counts,
        "test_label_counts": test_label_counts,
    }
    (output_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    (output_dir / "registry.json").write_text(
        json.dumps(
            {
                "model_name": "churn",
                "model_version": model_version,
                "status": "challenger",
                "artifact_uri": str(output_dir.resolve()),
                "dataset_version": dataset_version,
                "feature_version": feature_version,
                "metrics": results[champion],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="artifacts/churn/synthetic.csv")
    parser.add_argument("--artifacts", default="artifacts/churn/model")
    parser.add_argument("--generate-users", type=int, default=10_000)
    args = parser.parse_args()
    dataset = Path(args.dataset)
    if not dataset.exists():
        write_csv(dataset, users=args.generate_users)
    print(json.dumps(train_dataset(dataset, args.artifacts), indent=2))


if __name__ == "__main__":
    main()
