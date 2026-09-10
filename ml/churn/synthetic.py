"""Reproducible synthetic churn data for local development and pipeline tests."""

import argparse
import csv
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

FEATURE_COLUMNS = [
    "logins_7d",
    "logins_30d",
    "sessions_30d",
    "feature_actions_30d",
    "payment_failures_90d",
    "days_since_last_activity",
    "account_age_days",
    "usage_change_30d",
]


def generate_rows(users: int = 10_000, seed: int = 42) -> list[dict[str, float | int | str]]:
    rng = random.Random(seed)
    base_time = datetime(2026, 1, 1, tzinfo=UTC)
    rows: list[dict[str, float | int | str]] = []
    for index in range(users):
        logins_30d = rng.randint(0, 45)
        logins_7d = min(logins_30d, rng.randint(0, 14))
        sessions_30d = max(logins_30d, rng.randint(0, 60))
        feature_actions = rng.randint(0, 40)
        payment_failures = 1 if rng.random() < 0.08 else 0
        days_since_activity = rng.randint(0, 30)
        account_age = rng.randint(7, 730)
        usage_change = round(rng.uniform(-1.0, 0.8), 4)
        latent_risk = (
            -1.2
            - 0.05 * logins_7d
            - 0.03 * feature_actions
            + 0.10 * days_since_activity
            + 0.75 * payment_failures
            - 1.1 * usage_change
        )
        churn_probability = 1 / (1 + pow(2.71828, -latent_risk))
        label = int(rng.random() < churn_probability)
        rows.append(
            {
                "user_id": f"usr_synth_{index:06d}",
                **{column: value for column, value in zip(
                    FEATURE_COLUMNS,
                    [
                        logins_7d,
                        logins_30d,
                        sessions_30d,
                        feature_actions,
                        payment_failures,
                        days_since_activity,
                        account_age,
                        usage_change,
                    ],
                )},
                "label": label,
                "observed_at": (
                    base_time - timedelta(days=rng.randint(0, 60))
                ).isoformat(),
            }
        )
    return rows


def write_csv(path: str | Path, users: int = 10_000, seed: int = 42) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = generate_rows(users=users, seed=seed)
    with output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["user_id", *FEATURE_COLUMNS, "label", "observed_at"])
        writer.writeheader()
        writer.writerows(rows)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="artifacts/churn/synthetic.csv")
    parser.add_argument("--users", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    print(write_csv(args.output, users=args.users, seed=args.seed))


if __name__ == "__main__":
    main()
