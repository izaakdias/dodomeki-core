#!/usr/bin/env python3
"""Create a deterministic, isolated workspace fixture for local product testing.

The fixture is intentionally stored outside the development database and never
touches AWS. It contains enough data to exercise churn, conversion, LTV,
next-best-action, anomaly, module activation, and read-only code discovery UI.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from ml.churn.baseline import score_baseline
from ml.churn.features import build_features
from services.api.app.domain.database import (
    BillingSubscriptionRecord,
    Database,
    DeploymentRecord,
    MembershipRecord,
    WorkspacePlanRecord,
    WorkspaceRecord,
)
from services.api.app.domain.repositories import (
    SQLAlchemyEventRepository,
    StoredEvent,
    StoredOutcome,
)

DEFAULT_DB = Path(".artifacts/mock/predictive_mock.db")
DEFAULT_WORKSPACE = "workspace_mock"
DEFAULT_USERS = 48


def _database_url(path: Path) -> str:
    return f"sqlite:///{path.resolve()}"


def _event(
    repository: SQLAlchemyEventRepository,
    workspace_id: str,
    user_id: str,
    name: str,
    timestamp: datetime,
    ordinal: int,
    properties: dict[str, Any] | None = None,
) -> bool:
    return repository.insert_event(
        StoredEvent(
            workspace_id=workspace_id,
            event_id=f"mock-{user_id}-{ordinal:02d}-{name}",
            user_id=user_id,
            event=name,
            timestamp=timestamp,
            properties=properties or {},
        )
    )


def _seed_workspace(repository: SQLAlchemyEventRepository, workspace_id: str) -> None:
    now = datetime.now(UTC)
    with repository.database.Session.begin() as session:
        session.add(
            WorkspaceRecord(
                id=workspace_id,
                name="Mock Product Workspace",
                owner_user_id="mock_owner",
                created_at=now - timedelta(days=180),
            )
        )
        session.add(
            MembershipRecord(
                workspace_id=workspace_id,
                user_id="mock_owner",
                role="owner",
                created_at=now - timedelta(days=180),
            )
        )
        session.add(
            WorkspacePlanRecord(
                workspace_id=workspace_id,
                plan="growth",
                updated_at=now,
            )
        )
        session.add(
            BillingSubscriptionRecord(
                workspace_id=workspace_id,
                plan="growth",
                status="active",
                provider="none",
                current_period_start=now - timedelta(days=10),
                current_period_end=now + timedelta(days=20),
                updated_at=now,
            )
        )
        session.add(
            DeploymentRecord(
                workspace_id=workspace_id,
                isolation_mode="shared",
                endpoint_name=None,
                region="sa-east-1",
                data_residency="sa-east-1",
                status="shared",
                updated_at=now,
            )
        )


def _seed_modules(repository: SQLAlchemyEventRepository, workspace_id: str) -> None:
    configs = {
        "churn": {
            "label_type": "event",
            "positive_event": "subscription_cancelled",
            "prediction_window_days": 30,
            "minimum_activity_days": 7,
        },
        "conversion": {
            "label_type": "event",
            "positive_event": "subscription_started",
            "prediction_window_days": 14,
            "action_by_intent": {
                "high": "send_personalized_offer",
                "medium": "invite_to_demo",
                "low": "continue_nurture",
            },
        },
        "ltv": {
            "horizon_days": 365,
            "currency": "BRL",
            "revenue_event": "payment_succeeded",
            "revenue_property": "mrr",
            "default_monthly_value": 49.0,
        },
        "actions": {
            "actions": {
                "churn_high": "retention_outreach",
                "conversion_high": "send_personalized_offer",
                "inactive": "reactivation_message",
                "engagement": "product_education",
            },
            "execution_mode": "recommendation",
            "cooldown_minutes": 1440,
        },
        "anomalies": {
            "minimum_cohort_size": 20,
            "z_score_threshold": 2.5,
            "lookback_days": 30,
            "enabled_features": ["logins_30d", "feature_actions_30d", "days_since_last_activity"],
        },
    }
    for model_name, config in configs.items():
        repository.save_model_config(workspace_id, model_name, config)
        repository.set_module_enabled(workspace_id, model_name, True, config)
    repository.set_module_enabled(workspace_id, "event_discovery", True)


def _seed_users_and_predictions(
    repository: SQLAlchemyEventRepository,
    workspace_id: str,
    user_count: int,
) -> dict[str, int]:
    now = datetime.now(UTC)
    counts = {"users": 0, "events": 0, "predictions": 0, "high": 0, "medium": 0, "low": 0}

    for index in range(user_count):
        user_id = f"mock_user_{index + 1:03d}"
        if index < user_count // 3:
            segment = "high"
            plan, mrr = "pro", 99.0
        elif index < (user_count * 2) // 3:
            segment = "medium"
            plan, mrr = "growth", 299.0
        else:
            segment = "low"
            plan, mrr = "starter", 49.0

        repository.add_identify(
            workspace_id,
            user_id,
            {
                "plan": plan,
                "mrr": mrr,
                "account_age_days": 180,
                "segment": segment,
            },
        )
        counts["users"] += 1

        ordinal = 0
        user_events_inserted = 0

        def add(
            name: str,
            days_ago: int,
            properties: dict[str, Any] | None = None,
            target_user_id: str = user_id,
        ) -> None:
            nonlocal ordinal
            nonlocal user_events_inserted
            nonlocal counts
            ordinal += 1
            created = _event(
                repository,
                workspace_id,
                target_user_id,
                name,
                now - timedelta(days=days_ago),
                ordinal,
                properties,
            )
            if created:
                counts["events"] += 1
                user_events_inserted += 1

        add("signup", 180)
        add("subscription_started", 160, {"plan": plan})
        add("payment_succeeded", 90, {"mrr": mrr, "currency": "BRL"})

        if segment == "high":
            add("feature_used", 25, {"feature": "reports"})
            add("payment_failed", 24, {"reason": "card_declined"})
            add("login", 22)
        elif segment == "medium":
            add("feature_used", 20, {"feature": "reports"})
            add("login", 17)
            add("login", 9)
        else:
            add("feature_used", 10, {"feature": "reports"})
            add("feature_used", 4, {"feature": "exports"})
            add("feature_used", 2, {"feature": "automation"})
            add("login", 6)
            add("login", 3)
            add("login", 1)

        events = repository.user_events(workspace_id, user_id)
        features = build_features(events, repository.user_traits(workspace_id, user_id), now=now)
        repository.save_features(workspace_id, user_id, features)
        result = score_baseline(features)
        risk = "high" if result.score >= 0.70 else "medium" if result.score >= 0.40 else "low"
        prediction_id = uuid4()
        repository.save_prediction(
            {
                "id": str(prediction_id),
                "workspace_id": workspace_id,
                "user_id": user_id,
                "model_name": "churn",
                "model_version": "churn_baseline_v0",
                "engine_state": "cold_start",
                "score": result.score,
                "risk": risk,
                "reasons": result.reasons,
                "generated_at": now - timedelta(days=180) + timedelta(minutes=3, seconds=index),
            }
        )
        repository.increment_usage(workspace_id, events=user_events_inserted, predictions=1)
        counts["predictions"] += 1
        counts[risk] += 1

        outcome = "churned" if segment == "high" else "retained"
        repository.add_outcome(
            StoredOutcome(
                workspace_id=workspace_id,
                user_id=user_id,
                prediction_id=prediction_id,
                outcome=outcome,
                timestamp=now - timedelta(days=1),
                value={"mrr": mrr, "segment": segment},
            )
        )

    return counts


def _seed_code_discovery(repository: SQLAlchemyEventRepository, workspace_id: str) -> dict[str, int]:
    connection = repository.create_code_connection(
        workspace_id,
        "https://github.com/mock-org/mock-product",
        "main",
        ["src", "app"],
        datetime.now(UTC) + timedelta(days=30),
    )
    scan = repository.create_code_scan(workspace_id, connection.id, connection.ref)
    findings = [
        ("subscription_cancelled", "churn", "src/billing/events.ts", 42, "track('subscription_cancelled')", ["churn", "event_discovery"]),
        ("subscription_started", "conversion", "src/billing/events.ts", 18, "track('subscription_started')", ["conversion", "event_discovery"]),
        ("payment_succeeded", "revenue", "src/payments/handlers.py", 73, "event='payment_succeeded'", ["ltv", "event_discovery"]),
    ]
    for event_name, category, file_path, line, evidence, suggested in findings:
        finding = repository.create_code_finding(
            workspace_id,
            scan.id,
            event_name,
            category,
            file_path,
            line,
            "typescript" if file_path.endswith(".ts") else "python",
            0.98,
            evidence,
            suggested,
        )
        repository.approve_code_finding(workspace_id, scan.id, finding.id, suggested[0])
    repository.complete_code_scan(workspace_id, scan.id, files_scanned=12, findings_count=len(findings))
    return {"connections": 1, "scans": 1, "findings": len(findings)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite file for the isolated fixture")
    parser.add_argument("--workspace-id", default=DEFAULT_WORKSPACE)
    parser.add_argument("--users", type=int, default=DEFAULT_USERS)
    parser.add_argument("--reset", action="store_true", help="reset only the target mock database before seeding")
    args = parser.parse_args()
    if args.users < 6:
        parser.error("--users must be at least 6 to exercise all risk segments")

    args.db.parent.mkdir(parents=True, exist_ok=True)
    database = Database(_database_url(args.db))
    repository = SQLAlchemyEventRepository(database, auto_create=True)
    if args.reset:
        repository.reset()

    if repository.list_workspace_modules(args.workspace_id):
        raise SystemExit(f"workspace {args.workspace_id!r} already has data; rerun with --reset")

    _seed_workspace(repository, args.workspace_id)
    _seed_modules(repository, args.workspace_id)
    user_counts = _seed_users_and_predictions(repository, args.workspace_id, args.users)
    code_counts = _seed_code_discovery(repository, args.workspace_id)
    summary = {
        "database": str(args.db.resolve()),
        "workspace_id": args.workspace_id,
        **user_counts,
        **code_counts,
        "usage": repository.usage(args.workspace_id),
        "activation": repository.activation_metrics(args.workspace_id),
        "modules_enabled": [
            record.module_key
            for record in repository.list_workspace_modules(args.workspace_id)
            if record.enabled
        ],
    }
    print(json.dumps(summary, indent=2, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
