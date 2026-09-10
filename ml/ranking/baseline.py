"""Transparent ranking baseline for context/candidate scoring."""

from __future__ import annotations

import random
from typing import Any


def _number(candidate: dict[str, Any], key: str) -> float:
    try:
        return float(candidate.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def rank_candidates(
    context: dict[str, Any],
    candidates: list[dict[str, Any]],
    limit: int | None = None,
    exploration_epsilon: float = 0.0,
    seed: str | None = None,
) -> list[dict[str, Any]]:
    """Rank candidates using normalized business signals with stable tie-breaking."""

    del context
    scored: list[dict[str, Any]] = []
    for candidate in candidates:
        quality = max(0.0, min(1.0, _number(candidate, "quality")))
        relevance = max(0.0, min(1.0, _number(candidate, "relevance")))
        availability = max(0.0, min(1.0, _number(candidate, "availability")))
        recency = max(0.0, min(1.0, _number(candidate, "recency")))
        score = round(0.40 * relevance + 0.30 * quality + 0.20 * availability + 0.10 * recency, 6)
        reasons = []
        for name, value, explanation in (
            ("relevance", relevance, "aderência ao contexto"),
            ("quality", quality, "qualidade do candidato"),
            ("availability", availability, "disponibilidade atual"),
            ("recency", recency, "sinal recente"),
        ):
            if value > 0:
                reasons.append({"feature": name, "impact": round(value, 6), "explanation": explanation})
        scored.append(
            {
                "candidate_id": str(candidate.get("candidate_id", "")),
                "score": score,
                "reasons": reasons,
            }
        )
    scored.sort(key=lambda item: (-item["score"], item["candidate_id"]))
    if (
        exploration_epsilon > 0
        and len(scored) > 1
        and random.Random(seed or "ranking").random() < exploration_epsilon
    ):
        explore_index = random.Random(f"{seed or 'ranking'}:candidate").randrange(1, len(scored))
        scored[0], scored[explore_index] = scored[explore_index], scored[0]
        scored[0]["reasons"] = [
            *scored[0]["reasons"],
            {"feature": "exploration", "impact": exploration_epsilon, "explanation": "exploração controlada"},
        ]
    selected = scored if limit is None else scored[:limit]
    for index, item in enumerate(selected, start=1):
        item["rank"] = index
    return selected
