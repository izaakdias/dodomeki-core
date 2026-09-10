from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BaselineResult:
    score: float
    reasons: list[dict[str, float | str]]


def score_baseline(features: dict[str, float]) -> BaselineResult:
    """Cold-start scoring until there are enough labeled outcomes for supervised training."""
    score = 0.20
    reasons: list[dict[str, float | str]] = []

    days = features["days_since_last_activity"]
    if days >= 14:
        impact = min(0.45, 0.18 + (days - 14) * 0.01)
        score += impact
        reasons.append({"feature": "days_since_last_activity", "impact": impact, "explanation": f"sem atividade há {int(days)} dias"})
    elif days >= 7:
        impact = 0.15
        score += impact
        reasons.append({"feature": "days_since_last_activity", "impact": impact, "explanation": f"última atividade há {int(days)} dias"})

    if features["logins_30d"] == 0:
        impact = 0.18
        score += impact
        reasons.append({"feature": "logins_30d", "impact": impact, "explanation": "nenhum login nos últimos 30 dias"})
    elif features["logins_30d"] <= 2:
        impact = 0.08
        score += impact
        reasons.append({"feature": "logins_30d", "impact": impact, "explanation": "baixa frequência de login"})

    usage_change = features.get("usage_change_30d", 0.0)
    if usage_change <= -0.50:
        impact = 0.16
        score += impact
        reasons.append({"feature": "usage_change_30d", "impact": impact, "explanation": "uso caiu mais de 50%"})
    elif usage_change <= -0.25:
        impact = 0.08
        score += impact
        reasons.append({"feature": "usage_change_30d", "impact": impact, "explanation": "uso caiu mais de 25%"})

    failures = features["payment_failures_90d"]
    if failures:
        impact = min(0.20, failures * 0.10)
        score += impact
        reasons.append({"feature": "payment_failures_90d", "impact": impact, "explanation": f"{int(failures)} falha(s) de pagamento"})

    return BaselineResult(score=min(score, 0.99), reasons=reasons[:3])
