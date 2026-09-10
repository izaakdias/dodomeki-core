"""Portable SageMaker inference handler for the churn logistic champion."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def model_fn(model_dir: str) -> dict[str, Any]:
    with Path(model_dir, "model.json").open(encoding="utf-8") as file:
        return json.load(file)


def input_fn(request_body: str | bytes, request_content_type: str) -> dict[str, Any]:
    if request_content_type != "application/json":
        raise ValueError("only application/json is supported")
    if isinstance(request_body, bytes):
        request_body = request_body.decode("utf-8")
    payload = json.loads(request_body)
    if isinstance(payload, dict) and "features" in payload:
        return payload["features"]
    if not isinstance(payload, dict):
        raise TypeError("payload must be an object with a features field")
    return payload


def _score(model: dict[str, Any], features: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    contributions: list[tuple[str, float]] = []
    linear = float(model["intercept"])
    for column, mean, scale, coefficient in zip(
        model["feature_columns"], model["means"], model["scales"], model["coefficients"]
    ):
        value = float(features.get(column, 0.0))
        standardized = (value - mean) / (scale or 1.0)
        contribution = coefficient * standardized
        linear += contribution
        contributions.append((column, contribution))
    score = 1.0 / (1.0 + math.exp(-max(-40.0, min(40.0, linear))))
    reasons = [
        {
            "feature": column,
            "impact": round(abs(contribution), 6),
            "explanation": f"{column} contribuiu para o score em {contribution:+.3f}",
        }
        for column, contribution in sorted(contributions, key=lambda item: abs(item[1]), reverse=True)[:3]
        if contribution != 0
    ]
    return score, reasons


def predict_fn(features: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    score, reasons = _score(model, features)
    return {
        "score": score,
        "model_version": model["model_version"],
        "reasons": reasons,
    }


def output_fn(prediction: dict[str, Any], accept: str) -> str:
    if accept not in {"application/json", "*/*"}:
        raise ValueError("only application/json is supported")
    return json.dumps(prediction, ensure_ascii=False)
