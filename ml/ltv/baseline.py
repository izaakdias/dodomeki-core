"""Transparent customer lifetime value baseline.

The baseline is deliberately conservative: it never invents revenue when the
workspace has not identified a monetary trait, and its reasons expose exactly
which engagement signals changed the estimate.
"""

from __future__ import annotations

from typing import Any

PLAN_MRR = {"free": 0.0, "starter": 49.0, "pro": 99.0, "growth": 299.0, "enterprise": 999.0}


def score_ltv(
    features: dict[str, Any],
    traits: dict[str, Any] | None = None,
    *,
    horizon_days: int = 365,
) -> dict[str, Any]:
    traits = traits or {}
    raw_mrr = traits.get("mrr", traits.get("monthly_revenue", traits.get("plan_mrr")))
    try:
        mrr = float(raw_mrr) if raw_mrr is not None else PLAN_MRR.get(str(traits.get("plan", "")).lower(), 0.0)
    except (TypeError, ValueError):
        mrr = 0.0
    mrr = max(0.0, mrr)
    engagement = min(
        1.0,
        0.15 * min(float(features.get("logins_30d", 0) or 0), 20) / 20
        + 0.45 * min(float(features.get("feature_actions_30d", 0) or 0), 30) / 30
        + 0.40 * min(float(features.get("sessions_30d", 0) or 0), 40) / 40,
    )
    inactivity = min(float(features.get("days_since_last_activity", 30) or 30), 90.0)
    retention_factor = max(0.15, 1.0 - inactivity / 120.0)
    months = horizon_days / 30.0
    value = round(mrr * months * (0.55 + 0.45 * engagement) * retention_factor, 2)
    reasons = [
        {
            "feature": "mrr",
            "impact": round(mrr, 2),
            "explanation": f"receita mensal identificada de R$ {mrr:.2f}",
        },
        {
            "feature": "engagement",
            "impact": round(engagement, 4),
            "explanation": "engajamento calculado por logins, sessões e ações",
        },
        {
            "feature": "days_since_last_activity",
            "impact": round(inactivity / 120.0, 4),
            "explanation": f"última atividade há {int(inactivity)} dias",
        },
    ]
    return {
        "predicted_ltv": value,
        "confidence": round(0.25 + 0.55 * engagement + (0.15 if mrr else 0.0), 4),
        "reasons": reasons,
        "model_version": "ltv_baseline_v0",
        "currency": "BRL",
        "horizon_days": horizon_days,
    }
