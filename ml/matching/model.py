"""Small, serializable matching model with an optional scikit-learn backend."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from .features import build_pair_features, feature_names


def _sigmoid(value: float) -> float:
    value = max(-40.0, min(40.0, value))
    return 1.0 / (1.0 + math.exp(-value))


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "default"


@dataclass(frozen=True, slots=True)
class MatchModel:
    model_name: str
    version: str
    algorithm: str
    feature_names: tuple[str, ...]
    coefficients: tuple[float, ...]
    intercept: float
    metrics: dict[str, float | int]
    training_examples: int
    trained_at: datetime


def _fallback_fit(matrix: list[list[float]], labels: list[int]) -> tuple[list[float], float, str]:
    positives = [row for row, label in zip(matrix, labels) if label]
    negatives = [row for row, label in zip(matrix, labels) if not label]
    positive_rate = sum(labels) / len(labels)
    prior = math.log(max(0.01, min(0.99, positive_rate)) / max(0.01, 1.0 - positive_rate))
    positive_means = [sum(row[index] for row in positives) / len(positives) for index in range(len(matrix[0]))]
    negative_means = [sum(row[index] for row in negatives) / len(negatives) for index in range(len(matrix[0]))]
    coefficients = [4.0 * (positive - negative) for positive, negative in zip(positive_means, negative_means)]
    return coefficients, prior, "centroid_logit_v0"


def fit_match_model(examples: list[dict[str, Any]], model_name: str) -> MatchModel:
    """Fit a binary compatibility model from labeled profile pairs."""

    labels = [1 if float(example["label"]) >= 0.5 else 0 for example in examples]
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count
    if len(examples) < 4 or positive_count < 2 or negative_count < 2:
        raise ValueError("at least 4 examples with 2 positive and 2 negative labels are required")

    names = feature_names(examples)
    if not names:
        raise ValueError("training profiles must contain at least one comparable field")
    matrix = [build_pair_features(example["profile"], example["candidate"], names) for example in examples]
    coefficients: list[float]
    intercept: float
    algorithm: str
    try:
        from sklearn.linear_model import LogisticRegression

        estimator = LogisticRegression(max_iter=500, random_state=0)
        estimator.fit(matrix, labels)
        coefficients = [float(value) for value in estimator.coef_[0]]
        intercept = float(estimator.intercept_[0])
        algorithm = "logistic_regression"
    except (ImportError, ValueError):
        coefficients, intercept, algorithm = _fallback_fit(matrix, labels)

    probabilities = [
        _sigmoid(intercept + sum(coefficient * value for coefficient, value in zip(coefficients, row)))
        for row in matrix
    ]
    accuracy = sum((probability >= 0.5) == bool(label) for probability, label in zip(probabilities, labels)) / len(labels)
    trained_at = datetime.now(UTC)
    return MatchModel(
        model_name=model_name,
        version=f"match_{_slug(model_name)}_{uuid4().hex[:10]}",
        algorithm=algorithm,
        feature_names=tuple(names),
        coefficients=tuple(coefficients),
        intercept=intercept,
        metrics={
            "accuracy": round(accuracy, 6),
            "positive_rate": round(positive_count / len(labels), 6),
            "sample_count": len(labels),
            "positive_count": positive_count,
            "negative_count": negative_count,
            "feature_count": len(names),
        },
        training_examples=len(examples),
        trained_at=trained_at,
    )


def score_pair(
    model: MatchModel | None,
    profile: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[float, list[dict[str, Any]]]:
    """Score one pair and return human-readable feature contributions."""

    if model is None:
        names = feature_names([{"profile": profile, "candidate": candidate, "label": 0}])
        values = build_pair_features(profile, candidate, names)
        score = sum(values) / len(values) if values else 0.0
        contributions = [(name, value) for name, value in zip(names, values) if value > 0]
    else:
        values = build_pair_features(profile, candidate, model.feature_names)
        contributions = [
            (name, coefficient * value)
            for name, coefficient, value in zip(model.feature_names, model.coefficients, values)
            if abs(coefficient * value) > 0.001
        ]
        score = _sigmoid(model.intercept + sum(coefficient * value for coefficient, value in zip(model.coefficients, values)))

    contributions.sort(key=lambda item: abs(item[1]), reverse=True)
    reasons = [
        {
            "feature": name.removeprefix("similarity:"),
            "impact": round(float(impact), 6),
            "explanation": "atributo semelhante entre os perfis" if impact >= 0 else "atributo reduziu a compatibilidade",
        }
        for name, impact in contributions[:5]
    ]
    return round(max(0.0, min(1.0, score)), 6), reasons
