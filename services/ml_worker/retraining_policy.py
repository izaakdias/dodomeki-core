"""Deterministic policy for scheduled and event-driven retraining."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True, slots=True)
class RetrainingDecision:
    due: bool
    reasons: tuple[str, ...]


def retraining_decision(
    *,
    events_since_training: int,
    outcomes_since_training: int,
    last_trained_at: datetime | None,
    now: datetime | None = None,
    minimum_events: int = 1_000,
    minimum_outcomes: int = 50,
    cadence_days: int = 7,
    drift_detected: bool = False,
) -> RetrainingDecision:
    """Return whether a workspace/model should enter the training queue."""

    current = (now or datetime.now(UTC)).astimezone(UTC)
    reasons: list[str] = []
    if events_since_training >= minimum_events:
        reasons.append("event_volume")
    if outcomes_since_training >= minimum_outcomes:
        reasons.append("outcome_volume")
    if drift_detected:
        reasons.append("feature_drift")
    if last_trained_at is None or current - last_trained_at.astimezone(UTC) >= timedelta(days=cadence_days):
        reasons.append("weekly_cadence")
    return RetrainingDecision(due=bool(reasons), reasons=tuple(reasons))
