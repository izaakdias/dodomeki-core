from datetime import UTC, datetime
from typing import Any

from services.api.app.domain.repositories import StoredEvent


def build_features(
    events: list[StoredEvent],
    traits: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, float]:
    """Small deterministic feature set for the MVP baseline.

    This module is deliberately independent of storage so the same feature logic can later
    run in the offline training job and in the online feature materializer.
    """
    now = now or datetime.now(UTC)
    logins = [event for event in events if event.event in {"login", "session_started"}]
    payment_failures = [event for event in events if event.event == "payment_failed"]
    feature_usage = [
        event
        for event in events
        if event.event in {"feature_used", "project_created", "campaign_created"}
    ]
    last_activity = max((event.timestamp for event in events), default=None)
    if last_activity is not None and last_activity.tzinfo is None:
        last_activity = last_activity.replace(tzinfo=UTC)
    recent_cutoff = now.timestamp() - 7 * 24 * 60 * 60
    previous_cutoff = now.timestamp() - 30 * 24 * 60 * 60
    recent_actions = sum(
        1
        for event in feature_usage
        if event.timestamp.timestamp() >= recent_cutoff
    )
    previous_actions = sum(
        1
        for event in feature_usage
        if previous_cutoff <= event.timestamp.timestamp() < recent_cutoff
    )
    usage_change = (
        (recent_actions - previous_actions) / previous_actions
        if previous_actions
        else 0.0
    )
    traits = traits or {}

    return {
        "logins_7d": float(sum(event.timestamp.timestamp() >= recent_cutoff for event in logins)),
        "logins_30d": float(len(logins)),
        "sessions_30d": float(
            sum(event.event in {"session_started", "login"} for event in events)
        ),
        "payment_failures_90d": float(len(payment_failures)),
        "feature_actions_30d": float(len(feature_usage)),
        "account_age_days": float(traits.get("account_age_days", 0) or 0),
        "usage_change_30d": float(usage_change),
        "days_since_last_activity": (
            float(max(0, (now - last_activity).days)) if last_activity else 30.0
        ),
    }
