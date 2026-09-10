"""Script-mode entry point for the managed churn training job."""

from __future__ import annotations

import csv
import glob
import json
import shutil
from datetime import datetime
from pathlib import Path

from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATURE_COLUMNS = [
    "logins_7d",
    "logins_30d",
    "sessions_30d",
    "feature_actions_30d",
    "payment_failures_90d",
    "days_since_last_activity",
    "account_age_days",
    "usage_change_30d",
]


def load_rows() -> list[dict[str, str]]:
    paths = glob.glob("/opt/ml/input/data/train/*.csv")
    if not paths:
        raise RuntimeError("no CSV dataset found in the train channel")
    with Path(paths[0]).open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def main() -> None:
    rows = sorted(load_rows(), key=lambda row: (datetime.fromisoformat(row["observed_at"]), row["user_id"]))
    if len(rows) < 2:
        raise RuntimeError("managed training dataset needs at least two rows")
    split = max(1, int(len(rows) * 0.8))
    train_rows = rows[:split]
    labels = [int(row["label"]) for row in train_rows]
    if len(set(labels)) < 2:
        raise RuntimeError("managed training split needs positive and negative labels")
    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=500),
    )
    model.fit(
        [[float(row[column]) for column in FEATURE_COLUMNS] for row in train_rows],
        labels,
    )
    scaler = model.named_steps["standardscaler"]
    classifier = model.named_steps["logisticregression"]
    output = Path("/opt/ml/model")
    output.mkdir(parents=True, exist_ok=True)
    (output / "model.json").write_text(
        json.dumps(
            {
                "model_name": "churn",
                "model_version": "sagemaker_training_job",
                "feature_columns": FEATURE_COLUMNS,
                "means": [float(value) for value in scaler.mean_],
                "scales": [float(value) for value in scaler.scale_],
                "coefficients": [float(value) for value in classifier.coef_[0]],
                "intercept": float(classifier.intercept_[0]),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    source_inference = Path(__file__).with_name("inference.py")
    if source_inference.exists():
        shutil.copy2(source_inference, output / "inference.py")
    (output / "metadata.json").write_text(
        json.dumps(
            {
                "model_name": "churn",
                "feature_version": "churn_features_v1",
                "train_rows": len(train_rows),
                "dataset_rows": len(rows),
                "split_strategy": "temporal",
            },
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
