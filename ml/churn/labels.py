"""Leakage-safe label construction for churn training examples."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from .metrics import DatasetRow


@dataclass(frozen=True, slots=True)
class ChurnLabelConfig:
    label_type: Literal["event", "inactivity"] = "event"
    positive_event: str = "subscription_cancelled"
    prediction_window_days: int = 30
    minimum_activity_days: int = 7


def _timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def label_prediction(
    prediction: Mapping[str, Any],
    outcomes: Sequence[Mapping[str, Any]],
    *,
    now: datetime,
    config: ChurnLabelConfig,
    activity_timestamps: Sequence[datetime] = (),
) -> int | None:
    """Return 1/0 only after the prediction window has matured; otherwise None."""
    generated_at = _timestamp(prediction["generated_at"])
    window_end = generated_at + timedelta(days=config.prediction_window_days)
    now = _timestamp(now)
    if now < window_end:
        return None

    user_id = str(prediction["user_id"])
    prediction_id = str(prediction.get("prediction_id") or prediction.get("id") or "")
    matching_outcomes = []
    for outcome in outcomes:
        outcome_time = _timestamp(outcome["timestamp"])
        if not generated_at < outcome_time <= window_end:
            continue
        same_prediction = prediction_id and str(outcome.get("prediction_id") or "") == prediction_id
        same_user = str(outcome.get("user_id")) == user_id
        if same_prediction or same_user:
            matching_outcomes.append(outcome)

    if config.label_type == "inactivity":
        activity_end = generated_at + timedelta(days=config.minimum_activity_days)
        had_activity = any(generated_at < _timestamp(value) <= activity_end for value in activity_timestamps)
        return 0 if had_activity else 1

    return int(any(str(outcome.get("outcome")) == config.positive_event for outcome in matching_outcomes))


def build_training_examples(
    predictions: Sequence[Mapping[str, Any]],
    feature_snapshots: Mapping[tuple[str, str], Mapping[str, Any]],
    outcomes: Sequence[Mapping[str, Any]],
    *,
    now: datetime,
    config: ChurnLabelConfig,
) -> list[DatasetRow]:
    """Join matured predictions to point-in-time feature snapshots and labels."""
    examples: list[DatasetRow] = []
    for prediction in predictions:
        workspace_id = str(prediction["workspace_id"])
        user_id = str(prediction["user_id"])
        label = label_prediction(prediction, outcomes, now=now, config=config)
        features = feature_snapshots.get((workspace_id, user_id))
        if label is None or not features:
            continue
        ordered = tuple(float(features[column]) for column in features["feature_columns"])
        examples.append(
            DatasetRow(
                user_id=user_id,
                features=ordered,
                label=label,
                observed_at=_timestamp(prediction["generated_at"]),
            )
        )
    return examples
