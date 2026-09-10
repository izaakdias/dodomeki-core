"""Lightweight feature drift calculations for online/offline monitoring."""

from __future__ import annotations

from collections.abc import Sequence
from math import log
from typing import Any


def population_stability_index(
    reference: Sequence[float], current: Sequence[float], bins: int = 10
) -> float:
    if not reference or not current:
        return 0.0
    lower = min(min(reference), min(current))
    upper = max(max(reference), max(current))
    if lower == upper:
        return 0.0
    width = (upper - lower) / bins
    reference_counts = [0] * bins
    current_counts = [0] * bins
    for value in reference:
        reference_counts[min(bins - 1, int((value - lower) / width))] += 1
    for value in current:
        current_counts[min(bins - 1, int((value - lower) / width))] += 1
    reference_total = len(reference)
    current_total = len(current)
    psi = 0.0
    for ref_count, current_count in zip(reference_counts, current_counts):
        ref_share = max(ref_count / reference_total, 1e-6)
        current_share = max(current_count / current_total, 1e-6)
        psi += (current_share - ref_share) * log(current_share / ref_share)
    return round(float(psi), 6)


def feature_drift_report(
    reference: dict[str, Sequence[float]], current: dict[str, Sequence[float]]
) -> dict[str, Any]:
    features: dict[str, dict[str, float | str]] = {}
    for name in sorted(set(reference) | set(current)):
        psi = population_stability_index(reference.get(name, []), current.get(name, []))
        features[name] = {"psi": psi, "status": "drift" if psi >= 0.2 else "stable"}
    drifted = sum(item["status"] == "drift" for item in features.values())
    return {"features": features, "drifted_features": drifted, "status": "drift" if drifted else "stable"}
