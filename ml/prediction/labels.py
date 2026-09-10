"""Generic leakage-safe event/window labels for prediction families."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any


def _timestamp(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def label_event_window(
    prediction: Mapping[str, Any],
    outcomes: Sequence[Mapping[str, Any]],
    *,
    now: datetime,
    positive_event: str,
    window_days: int,
) -> int | None:
    """Return a matured event label, independent of churn or conversion naming."""

    generated_at = _timestamp(prediction["generated_at"])
    window_end = generated_at + timedelta(days=window_days)
    if _timestamp(now) < window_end:
        return None
    prediction_id = str(prediction.get("prediction_id") or prediction.get("id") or "")
    user_id = str(prediction["user_id"])
    positive = any(
        generated_at < _timestamp(outcome["timestamp"]) <= window_end
        and str(outcome.get("outcome")) == positive_event
        and (
            (prediction_id and str(outcome.get("prediction_id") or "") == prediction_id)
            or str(outcome.get("user_id")) == user_id
        )
        for outcome in outcomes
    )
    return int(positive)
