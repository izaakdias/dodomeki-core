"""Cohort-relative anomaly detection without opaque model dependencies."""

from __future__ import annotations

from statistics import mean, pstdev
from typing import Any


def detect_anomalies(
    features: dict[str, Any],
    cohort: list[dict[str, Any]],
    *,
    threshold: float = 3.0,
) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    for name, raw_value in features.items():
        try:
            value = float(raw_value)
            values = [float(item[name]) for item in cohort if name in item]
        except (KeyError, TypeError, ValueError):
            continue
        if len(values) < 3:
            continue
        expected = mean(values)
        deviation = pstdev(values)
        if deviation <= 1e-9:
            continue
        z_score = abs(value - expected) / deviation
        if z_score < threshold:
            continue
        severity = "critical" if z_score >= threshold * 1.5 else "warning"
        direction = "acima" if value > expected else "abaixo"
        anomalies.append(
            {
                "feature": name,
                "value": round(value, 6),
                "expected": round(expected, 6),
                "z_score": round(z_score, 4),
                "severity": severity,
                "explanation": f"{name} está {direction} do padrão do workspace",
            }
        )
    return sorted(anomalies, key=lambda item: item["z_score"], reverse=True)[:5]
