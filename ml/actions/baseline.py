"""Safe, configurable next-best-action rules."""

from __future__ import annotations

from typing import Any

DEFAULT_ACTIONS = {
    "churn_high": "retention_outreach",
    "conversion_high": "send_personalized_offer",
    "inactive": "reactivation_message",
    "engagement": "product_education",
}


def recommend_action(
    features: dict[str, Any],
    *,
    churn_score: float,
    conversion_score: float,
    actions: dict[str, str] | None = None,
) -> dict[str, Any]:
    configured = {**DEFAULT_ACTIONS, **(actions or {})}
    if churn_score >= 0.70:
        return {
            "action": configured["churn_high"],
            "priority": "high",
            "confidence": round(churn_score, 4),
            "triggered_by": ["churn_high"],
            "rationale": "risco de churn alto pede uma intervenção de retenção",
        }
    if conversion_score >= 0.70:
        return {
            "action": configured["conversion_high"],
            "priority": "high",
            "confidence": round(conversion_score, 4),
            "triggered_by": ["conversion_high"],
            "rationale": "intenção de conversão alta indica uma janela de ação",
        }
    days = float(features.get("days_since_last_activity", 0) or 0)
    if days >= 14:
        return {
            "action": configured["inactive"],
            "priority": "medium",
            "confidence": 0.72,
            "triggered_by": ["inactive_14d"],
            "rationale": "usuário está inativo há pelo menos 14 dias",
        }
    return {
        "action": configured["engagement"],
        "priority": "low",
        "confidence": 0.55,
        "triggered_by": ["engagement_nurture"],
        "rationale": "manter o usuário engajado sem intervenção agressiva",
    }
