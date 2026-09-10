"""Temporal evaluation helpers for churn training and model promotion."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from typing import Any


@dataclass(frozen=True, slots=True)
class DatasetRow:
    user_id: str
    features: tuple[float, ...]
    label: int
    observed_at: datetime


class DatasetQualityError(ValueError):
    """Raised when a training dataset cannot support a trustworthy evaluation."""


def temporal_split(
    rows: Sequence[DatasetRow], test_fraction: float = 0.2
) -> tuple[list[DatasetRow], list[DatasetRow]]:
    if len(rows) < 2:
        raise DatasetQualityError("dataset needs at least two rows")
    if not 0 < test_fraction < 1:
        raise ValueError("test_fraction must be between 0 and 1")
    ordered = sorted(rows, key=lambda row: (row.observed_at, row.user_id))
    test_size = max(1, ceil(len(ordered) * test_fraction))
    split_index = len(ordered) - test_size
    if split_index < 1:
        raise DatasetQualityError("temporal split needs at least one training row")
    return ordered[:split_index], ordered[split_index:]


def validate_label_coverage(rows: Sequence[DatasetRow], minimum_per_class: int = 1) -> dict[str, int]:
    positives = sum(row.label == 1 for row in rows)
    negatives = sum(row.label == 0 for row in rows)
    if positives < minimum_per_class or negatives < minimum_per_class:
        raise DatasetQualityError(
            f"dataset needs at least {minimum_per_class} positive and negative labels"
        )
    return {"positive": positives, "negative": negatives}


def recall_at_top_fraction(
    labels: Sequence[int], scores: Sequence[float], fraction: float = 0.1
) -> float:
    if len(labels) != len(scores):
        raise ValueError("labels and scores must have the same length")
    if not labels:
        return 0.0
    positives = sum(label == 1 for label in labels)
    if positives == 0:
        return 0.0
    top_size = max(1, ceil(len(labels) * fraction))
    ranked = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)[:top_size]
    return sum(labels[index] == 1 for index in ranked) / positives


def brier_score(labels: Sequence[int], scores: Sequence[float]) -> float:
    if len(labels) != len(scores):
        raise ValueError("labels and scores must have the same length")
    if not labels:
        return 0.0
    return sum((score - label) ** 2 for label, score in zip(labels, scores)) / len(labels)


def expected_calibration_error(
    labels: Sequence[int], scores: Sequence[float], bins: int = 10
) -> float:
    if len(labels) != len(scores):
        raise ValueError("labels and scores must have the same length")
    if not labels:
        return 0.0
    buckets: list[list[int]] = [[] for _ in range(bins)]
    for index, score in enumerate(scores):
        bucket = min(bins - 1, max(0, int(score * bins)))
        buckets[bucket].append(index)
    total = len(labels)
    error = 0.0
    for bucket in buckets:
        if not bucket:
            continue
        confidence = sum(scores[index] for index in bucket) / len(bucket)
        accuracy = sum(labels[index] for index in bucket) / len(bucket)
        error += len(bucket) / total * abs(confidence - accuracy)
    return error


def evaluate_binary_model(model: Any, features: Sequence[Sequence[float]], labels: Sequence[int]) -> dict[str, float]:
    """Return the metrics used by the MVP promotion gate."""
    from sklearn.metrics import average_precision_score, roc_auc_score

    probabilities = [float(value) for value in model.predict_proba(features)[:, 1]]
    predictions = [int(value >= 0.5) for value in probabilities]
    positive_labels = sum(labels)
    true_positives = sum(label == 1 and prediction == 1 for label, prediction in zip(labels, predictions))
    recall = true_positives / positive_labels if positive_labels else 0.0
    return {
        "roc_auc": round(float(roc_auc_score(labels, probabilities)), 6),
        "pr_auc": round(float(average_precision_score(labels, probabilities)), 6),
        "recall": round(recall, 6),
        "recall_top_10": round(recall_at_top_fraction(labels, probabilities), 6),
        "brier_score": round(brier_score(labels, probabilities), 6),
        "expected_calibration_error": round(expected_calibration_error(labels, probabilities), 6),
    }


def promotion_allowed(
    challenger: dict[str, float], champion: dict[str, float] | None = None
) -> bool:
    """Apply the MVP gate: no top-decile recall regression plus metric improvement."""
    if challenger.get("recall_top_10", 0.0) < 0.0:
        return False
    if champion is None:
        return True
    if challenger.get("recall_top_10", 0.0) < champion.get("recall_top_10", 0.0):
        return False
    return (
        challenger.get("pr_auc", 0.0) > champion.get("pr_auc", 0.0)
        or challenger.get("roc_auc", 0.0) > champion.get("roc_auc", 0.0)
    )
