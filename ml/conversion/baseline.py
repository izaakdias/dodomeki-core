"""Deterministic conversion-intent baseline used before a trained model exists."""

from __future__ import annotations

from math import exp
from typing import Any


def _sigmoid(value: float) -> float:
    return 1.0 / (1.0 + exp(-value))


def score_conversion(features: dict[str, Any]) -> dict[str, Any]:
    """Return an interpretable probability and feature-level reasons."""

    logins = float(features.get("logins_7d", 0) or 0)
    actions = float(features.get("feature_actions_30d", 0) or 0)
    sessions = float(features.get("sessions_30d", 0) or 0)
    account_age = float(features.get("account_age_days", 0) or 0)
    days_since_activity = float(features.get("days_since_last_activity", 999) or 999)
    usage_change = float(features.get("usage_change_30d", 0) or 0)
    logit = (
        -2.1
        + 0.16 * min(logins, 14)
        + 0.045 * min(actions, 40)
        + 0.025 * min(sessions, 60)
        + 0.12 * min(account_age / 30, 12)
        - 0.12 * min(days_since_activity, 30)
        + 0.8 * usage_change
    )
    score = round(_sigmoid(logit), 6)
    contributions = [
        ("logins_7d", 0.16 * min(logins, 14), "atividade recente indica intenção"),
        ("feature_actions_30d", 0.045 * min(actions, 40), "uso de funcionalidades indica interesse"),
        ("sessions_30d", 0.025 * min(sessions, 60), "sessões recorrentes aumentam a intenção"),
        ("days_since_last_activity", -0.12 * min(days_since_activity, 30), "tempo sem atividade reduz a intenção"),
        ("usage_change_30d", 0.8 * usage_change, "mudança de uso altera a intenção"),
    ]
    reasons = [
        {
            "feature": feature,
            "impact": round(abs(impact), 6),
            "explanation": explanation,
        }
        for feature, impact, explanation in sorted(contributions, key=lambda item: abs(item[1]), reverse=True)[:3]
        if impact != 0
    ]
    intent = "high" if score >= 0.7 else "medium" if score >= 0.4 else "low"
    return {"score": score, "intent": intent, "reasons": reasons, "model_version": "conversion_baseline_v0"}
