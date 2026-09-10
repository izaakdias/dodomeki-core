"""Offline ranking metrics used for evaluation and regression tests."""

from __future__ import annotations

from collections.abc import Sequence
from math import log2


def ndcg_at_k(relevances: Sequence[float], k: int) -> float:
    if k <= 0 or not relevances:
        return 0.0
    values = list(relevances[:k])
    dcg = sum((2**value - 1) / log2(index + 2) for index, value in enumerate(values))
    ideal = sorted(relevances, reverse=True)[:k]
    idcg = sum((2**value - 1) / log2(index + 2) for index, value in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def average_precision_at_k(relevances: Sequence[int], k: int) -> float:
    if k <= 0:
        return 0.0
    values = list(relevances[:k])
    total_relevant = sum(relevances)
    if total_relevant == 0:
        return 0.0
    hits = 0
    precision_sum = 0.0
    for index, value in enumerate(values, start=1):
        if value:
            hits += 1
            precision_sum += hits / index
    return precision_sum / min(total_relevant, k)
