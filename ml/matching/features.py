"""Deterministic pairwise features for profile matching.

The feature builder deliberately avoids embeddings and vendor-specific services.
It makes the first model inspectable and keeps the API useful in a clean local
checkout. Teams can replace this module with domain-specific features later.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def flatten_profile(value: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested profile dictionaries while preserving scalar collections."""

    flattened: dict[str, Any] = {}
    for raw_key, item in value.items():
        key = f"{prefix}.{raw_key}" if prefix else str(raw_key)
        if isinstance(item, Mapping):
            flattened.update(flatten_profile(item, key))
        else:
            flattened[key] = item
    return flattened


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _tokens(value: Any) -> set[str]:
    return {token for token in str(value).lower().split() if token}


def similarity(left: Any, right: Any) -> float:
    """Return a normalized [0, 1] compatibility signal for two values."""

    if left is None or right is None:
        return 0.0
    if _is_number(left) and _is_number(right):
        scale = max(abs(float(left)), abs(float(right)), 1.0)
        return max(0.0, min(1.0, 1.0 - abs(float(left) - float(right)) / scale))
    if isinstance(left, bool) and isinstance(right, bool):
        return 1.0 if left == right else 0.0
    if isinstance(left, (list, tuple, set)) or isinstance(right, (list, tuple, set)):
        left_values = {str(item).strip().lower() for item in (left if isinstance(left, (list, tuple, set)) else [left])}
        right_values = {str(item).strip().lower() for item in (right if isinstance(right, (list, tuple, set)) else [right])}
        union = left_values | right_values
        return len(left_values & right_values) / len(union) if union else 1.0
    left_text = str(left).strip().lower()
    right_text = str(right).strip().lower()
    if left_text == right_text:
        return 1.0
    left_tokens = _tokens(left_text)
    right_tokens = _tokens(right_text)
    union = left_tokens | right_tokens
    return len(left_tokens & right_tokens) / len(union) if union else 0.0


def feature_names(examples: list[dict[str, Any]]) -> list[str]:
    paths: set[str] = set()
    for example in examples:
        paths.update(flatten_profile(example["profile"]))
        paths.update(flatten_profile(example["candidate"]))
    return [f"similarity:{path}" for path in sorted(paths)]


def build_pair_features(
    profile: Mapping[str, Any],
    candidate: Mapping[str, Any],
    names: list[str] | tuple[str, ...],
) -> list[float]:
    left = flatten_profile(profile)
    right = flatten_profile(candidate)
    return [
        similarity(left.get(name.removeprefix("similarity:")), right.get(name.removeprefix("similarity:")))
        for name in names
    ]
