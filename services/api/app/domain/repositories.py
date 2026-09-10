import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from ml.ranking.metrics import average_precision_at_k, ndcg_at_k

from .database import (
    ApiKeyRecord,
    AuditLogRecord,
    Base,
    BillingSubscriptionRecord,
    CodeConnectionRecord,
    CodeFindingRecord,
    CodeScanRecord,
    Database,
    DeploymentRecord,
    EventRecord,
    FeatureSnapshotRecord,
    IdentityRecord,
    IntegrationRecord,
    MatchFeedbackRecord,
    MatchModelRecord,
    MatchRequestRecord,
    MembershipRecord,
    ModelConfigRecord,
    ModelVersionRecord,
    OutcomeRecord,
    PredictionRecord,
    RankingFeedbackRecord,
    RankingRequestRecord,
    SignalRecord,
    StripeEventRecord,
    UsageDailyRecord,
    WebhookDeliveryRecord,
    WebhookEndpointRecord,
    WorkspaceModuleRecord,
    WorkspacePlanRecord,
    WorkspaceRecord,
)


def _outcome_is_positive(outcome: OutcomeRecord) -> bool:
    return outcome.outcome not in {"retained", "converted_false", "inactive", "no_show"}


def _outcome_value(outcome: OutcomeRecord, key: str) -> float:
    if isinstance(outcome.value, dict):
        try:
            return float(outcome.value.get(key, 0) or 0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


@dataclass(slots=True)
class StoredEvent:
    workspace_id: str
    event_id: str
    user_id: str
    event: str
    timestamp: datetime
    properties: dict[str, Any]
    idempotency_key: str | None = None


@dataclass(slots=True)
class StoredOutcome:
    workspace_id: str
    user_id: str
    outcome: str
    timestamp: datetime
    prediction_id: UUID | None = None
    value: Any = None


class EventRepository(Protocol):
    def insert_event(self, event: StoredEvent) -> bool: ...

    def event_by_id(self, workspace_id: str, event_id: str) -> StoredEvent | None: ...

    def mark_event_processed(self, workspace_id: str, event_id: str) -> None: ...

    def add_identify(self, workspace_id: str, user_id: str, traits: dict[str, Any]) -> None: ...

    def add_outcome(self, outcome: StoredOutcome) -> str: ...

    def user_events(self, workspace_id: str, user_id: str) -> list[StoredEvent]: ...

    def user_traits(self, workspace_id: str, user_id: str) -> dict[str, Any]: ...


class SQLAlchemyEventRepository:
    def __init__(self, database: Database, *, auto_create: bool = True) -> None:
        self.database = database
        if auto_create:
            self.database.create_all()

    def workspace_for_api_key(self, raw_key: str) -> str | None:
        import hashlib

        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(ApiKeyRecord).where(
                    ApiKeyRecord.key_hash == key_hash,
                    ApiKeyRecord.revoked.is_(False),
                )
            )
            if not record:
                return None
            record.last_used_at = datetime.now(UTC)
            return record.workspace_id

    def write_audit(
        self,
        action: str,
        resource_type: str,
        *,
        workspace_id: str | None = None,
        actor_user_id: str | None = None,
        resource_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        audit_id = str(uuid4())
        with self.database.Session.begin() as session:
            session.add(
                AuditLogRecord(
                    id=audit_id,
                    workspace_id=workspace_id,
                    actor_user_id=actor_user_id,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    audit_metadata=metadata or {},
                    created_at=datetime.now(UTC),
                )
            )
        return audit_id

    def create_workspace(self, name: str, owner_user_id: str) -> str:
        workspace_id = f"ws_{uuid4().hex[:16]}"
        with self.database.Session.begin() as session:
            now = datetime.now(UTC)
            session.add(
                WorkspaceRecord(
                    id=workspace_id,
                    name=name,
                    owner_user_id=owner_user_id,
                    created_at=now,
                )
            )
            session.add(
                MembershipRecord(
                    workspace_id=workspace_id,
                    user_id=owner_user_id,
                    role="owner",
                    created_at=now,
                )
            )
            session.add(
                WorkspacePlanRecord(
                    workspace_id=workspace_id,
                    plan="developer",
                    updated_at=now,
                )
            )
            session.add(
                BillingSubscriptionRecord(
                    workspace_id=workspace_id,
                    plan="developer",
                    status="active",
                    provider="none",
                    current_period_start=now,
                    current_period_end=now + timedelta(days=30),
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
        return workspace_id

    def list_workspaces(self, user_id: str) -> list[WorkspaceRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(WorkspaceRecord)
                    .join(MembershipRecord, MembershipRecord.workspace_id == WorkspaceRecord.id)
                    .where(MembershipRecord.user_id == user_id)
                    .order_by(WorkspaceRecord.created_at.asc())
                ).all()
            )

    def list_workspaces_with_roles(self, user_id: str) -> list[tuple[WorkspaceRecord, str]]:
        with self.database.Session() as session:
            return list(
                session.execute(
                    select(WorkspaceRecord, MembershipRecord.role)
                    .join(MembershipRecord, MembershipRecord.workspace_id == WorkspaceRecord.id)
                    .where(MembershipRecord.user_id == user_id)
                    .order_by(WorkspaceRecord.created_at.asc())
                ).all()
            )

    def workspace_role(self, workspace_id: str, user_id: str) -> str | None:
        with self.database.Session() as session:
            return session.scalar(
                select(MembershipRecord.role).where(
                    MembershipRecord.workspace_id == workspace_id,
                    MembershipRecord.user_id == user_id,
                )
            )

    def create_api_key(self, workspace_id: str, user_id: str, name: str) -> tuple[str, str]:
        import hashlib

        raw_key = f"pk_live_{secrets.token_urlsafe(32)}"
        prefix = raw_key[:16]
        with self.database.Session.begin() as session:
            membership = session.scalar(
                select(MembershipRecord).where(
                    MembershipRecord.workspace_id == workspace_id,
                    MembershipRecord.user_id == user_id,
                )
            )
            if not membership or membership.role not in {"owner", "admin"}:
                raise PermissionError("user is not allowed to manage workspace keys")
            session.add(
                ApiKeyRecord(
                    workspace_id=workspace_id,
                    name=name,
                    prefix=prefix,
                    key_hash=hashlib.sha256(raw_key.encode("utf-8")).hexdigest(),
                    revoked=False,
                    created_at=datetime.now(UTC),
                )
            )
        return raw_key, prefix

    def list_api_keys(self, workspace_id: str) -> list[ApiKeyRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(ApiKeyRecord)
                    .where(ApiKeyRecord.workspace_id == workspace_id)
                    .order_by(ApiKeyRecord.created_at.desc())
                ).all()
            )

    def revoke_api_key(self, workspace_id: str, key_id: str) -> bool:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(ApiKeyRecord).where(
                    ApiKeyRecord.workspace_id == workspace_id,
                    ApiKeyRecord.id == key_id,
                )
            )
            if not record:
                return False
            record.revoked = True
            return True

    def insert_event(self, event: StoredEvent) -> bool:
        try:
            with self.database.Session.begin() as session:
                existing = session.scalar(
                    select(EventRecord).where(
                        EventRecord.workspace_id == event.workspace_id,
                        EventRecord.event_id == event.event_id,
                    )
                )
                if existing:
                    return False
                session.add(
                    EventRecord(
                        workspace_id=event.workspace_id,
                        event_id=event.event_id,
                        idempotency_key=event.idempotency_key,
                        user_id=event.user_id,
                        event=event.event,
                        timestamp=event.timestamp,
                        properties=event.properties,
                        processed=False,
                    )
                )
                session.flush()
                return True
        except IntegrityError:
            # A concurrent request won the unique workspace/event constraint.
            return False

    def event_by_id(self, workspace_id: str, event_id: str) -> StoredEvent | None:
        with self.database.Session() as session:
            record = session.scalar(
                select(EventRecord).where(
                    EventRecord.workspace_id == workspace_id,
                    EventRecord.event_id == event_id,
                )
            )
            if not record:
                return None
            return StoredEvent(
                workspace_id=record.workspace_id,
                event_id=record.event_id,
                user_id=record.user_id,
                event=record.event,
                timestamp=record.timestamp,
                properties=record.properties or {},
                idempotency_key=record.idempotency_key,
            )

    def mark_event_processed(self, workspace_id: str, event_id: str) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(EventRecord).where(
                    EventRecord.workspace_id == workspace_id,
                    EventRecord.event_id == event_id,
                )
            )
            if record:
                record.processed = True

    def event_processed(self, workspace_id: str, event_id: str) -> bool | None:
        with self.database.Session() as session:
            record = session.scalar(
                select(EventRecord.processed).where(
                    EventRecord.workspace_id == workspace_id,
                    EventRecord.event_id == event_id,
                )
            )
            return bool(record) if record is not None else None

    def add_identify(self, workspace_id: str, user_id: str, traits: dict[str, Any]) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(IdentityRecord).where(
                    IdentityRecord.workspace_id == workspace_id,
                    IdentityRecord.user_id == user_id,
                )
            )
            if record:
                record.traits = {**record.traits, **traits}
                record.updated_at = datetime.now(UTC)
            else:
                session.add(
                    IdentityRecord(
                        workspace_id=workspace_id,
                        user_id=user_id,
                        traits=traits,
                        updated_at=datetime.now(UTC),
                    )
                )

    def add_outcome(self, outcome: StoredOutcome) -> str:
        outcome_id = str(uuid4())
        with self.database.Session.begin() as session:
            if outcome.prediction_id:
                prediction = session.get(PredictionRecord, str(outcome.prediction_id))
                if prediction is None or prediction.workspace_id != outcome.workspace_id:
                    raise ValueError("prediction does not belong to workspace")
                if prediction.user_id != outcome.user_id:
                    raise ValueError("outcome user does not match prediction user")
            session.add(
                OutcomeRecord(
                    id=outcome_id,
                    workspace_id=outcome.workspace_id,
                    prediction_id=str(outcome.prediction_id) if outcome.prediction_id else None,
                    user_id=outcome.user_id,
                    outcome=outcome.outcome,
                    timestamp=outcome.timestamp,
                    value=outcome.value,
                )
            )
        return outcome_id

    def user_events(self, workspace_id: str, user_id: str) -> list[StoredEvent]:
        with self.database.Session() as session:
            records = session.scalars(
                select(EventRecord)
                .where(EventRecord.workspace_id == workspace_id, EventRecord.user_id == user_id)
                .order_by(EventRecord.timestamp.asc())
            ).all()
            return [
                StoredEvent(
                    workspace_id=record.workspace_id,
                    event_id=record.event_id,
                    user_id=record.user_id,
                    event=record.event,
                    timestamp=record.timestamp,
                    properties=record.properties or {},
                    idempotency_key=record.idempotency_key,
                )
                for record in records
            ]

    def user_traits(self, workspace_id: str, user_id: str) -> dict[str, Any]:
        with self.database.Session() as session:
            record = session.scalar(
                select(IdentityRecord).where(
                    IdentityRecord.workspace_id == workspace_id,
                    IdentityRecord.user_id == user_id,
                )
            )
            return dict(record.traits or {}) if record else {}

    def identity_exists(self, workspace_id: str, user_id: str) -> bool:
        with self.database.Session() as session:
            return session.scalar(
                select(IdentityRecord.id).where(
                    IdentityRecord.workspace_id == workspace_id,
                    IdentityRecord.user_id == user_id,
                )
            ) is not None

    def save_features(
        self,
        workspace_id: str,
        user_id: str,
        features: dict[str, Any],
        feature_version: str = "churn_features_v1",
    ) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(FeatureSnapshotRecord).where(
                    FeatureSnapshotRecord.workspace_id == workspace_id,
                    FeatureSnapshotRecord.user_id == user_id,
                )
            )
            if record:
                record.features = features
                record.feature_version = feature_version
                record.updated_at = datetime.now(UTC)
            else:
                session.add(
                    FeatureSnapshotRecord(
                        workspace_id=workspace_id,
                        user_id=user_id,
                        feature_version=feature_version,
                        features=features,
                        updated_at=datetime.now(UTC),
                    )
                )

    def feature_drift_samples(
        self, workspace_id: str
    ) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
        with self.database.Session() as session:
            records = list(
                session.scalars(
                    select(FeatureSnapshotRecord)
                    .where(FeatureSnapshotRecord.workspace_id == workspace_id)
                    .order_by(FeatureSnapshotRecord.updated_at.asc())
                ).all()
            )
        midpoint = max(1, len(records) // 2)
        reference_records = records[:midpoint]
        current_records = records[midpoint:] or records[-1:]

        def collect(source: list[FeatureSnapshotRecord]) -> dict[str, list[float]]:
            values: dict[str, list[float]] = {}
            for record in source:
                for name, value in (record.features or {}).items():
                    try:
                        values.setdefault(name, []).append(float(value))
                    except (TypeError, ValueError):
                        continue
            return values

        return collect(reference_records), collect(current_records)

    def feature_snapshots(self, workspace_id: str) -> list[FeatureSnapshotRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(FeatureSnapshotRecord)
                    .where(FeatureSnapshotRecord.workspace_id == workspace_id)
                    .order_by(FeatureSnapshotRecord.updated_at.asc())
                ).all()
            )

    def save_signal(
        self,
        workspace_id: str,
        signal_type: str,
        *,
        user_id: str | None,
        score: float | None,
        payload: dict[str, Any],
        signal_id: str | None = None,
    ) -> str:
        identifier = signal_id or f"sig_{uuid4().hex}"
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(SignalRecord).where(
                    SignalRecord.workspace_id == workspace_id,
                    SignalRecord.signal_id == identifier,
                )
            )
            if record:
                record.score = score
                record.payload = payload
                record.status = "active"
                record.generated_at = datetime.now(UTC)
            else:
                session.add(
                    SignalRecord(
                        workspace_id=workspace_id,
                        signal_id=identifier,
                        signal_type=signal_type,
                        user_id=user_id,
                        score=score,
                        status="active",
                        payload=payload,
                        generated_at=datetime.now(UTC),
                    )
                )
        return identifier

    def list_signals(
        self,
        workspace_id: str,
        signal_type: str | None = None,
        user_id: str | None = None,
        limit: int = 100,
    ) -> list[SignalRecord]:
        with self.database.Session() as session:
            query = select(SignalRecord).where(SignalRecord.workspace_id == workspace_id)
            if signal_type:
                query = query.where(SignalRecord.signal_type == signal_type)
            if user_id:
                query = query.where(SignalRecord.user_id == user_id)
            return list(
                session.scalars(
                    query.order_by(SignalRecord.generated_at.desc()).limit(limit)
                ).all()
            )

    def count_identified_users(self, workspace_id: str) -> int:
        with self.database.Session() as session:
            result = session.scalar(
                select(func.count(IdentityRecord.id)).where(IdentityRecord.workspace_id == workspace_id)
            )
            return int(result or 0)

    def count_integrations(self, workspace_id: str) -> int:
        with self.database.Session() as session:
            result = session.scalar(
                select(func.count(IntegrationRecord.id)).where(
                    IntegrationRecord.workspace_id == workspace_id,
                    IntegrationRecord.enabled.is_(True),
                )
            )
            return int(result or 0)

    def create_integration(
        self,
        workspace_id: str,
        provider: str,
        name: str,
        config: dict[str, Any],
        secret_hash: str | None,
        secret_ciphertext: str | None = None,
    ) -> str:
        integration_id = str(uuid4())
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            session.add(
                IntegrationRecord(
                    id=integration_id,
                    workspace_id=workspace_id,
                    provider=provider,
                    name=name,
                    config=config,
                    secret_hash=secret_hash,
                    secret_ciphertext=secret_ciphertext,
                    enabled=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        return integration_id

    def list_integrations(self, workspace_id: str) -> list[IntegrationRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(IntegrationRecord)
                    .where(IntegrationRecord.workspace_id == workspace_id)
                    .order_by(IntegrationRecord.created_at.desc())
                ).all()
            )

    def integration(self, workspace_id: str, integration_id: str) -> IntegrationRecord | None:
        with self.database.Session() as session:
            return session.scalar(
                select(IntegrationRecord).where(
                    IntegrationRecord.workspace_id == workspace_id,
                    IntegrationRecord.id == integration_id,
                )
            )

    def integration_by_id(self, integration_id: str) -> IntegrationRecord | None:
        """Resolve an integration for its unauthenticated provider webhook URL."""
        with self.database.Session() as session:
            return session.scalar(select(IntegrationRecord).where(IntegrationRecord.id == integration_id))

    def disable_integration(self, workspace_id: str, integration_id: str) -> bool:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(IntegrationRecord).where(
                    IntegrationRecord.workspace_id == workspace_id,
                    IntegrationRecord.id == integration_id,
                )
            )
            if not record:
                return False
            record.enabled = False
            record.updated_at = datetime.now(UTC)
            return True

    def subscription(self, workspace_id: str) -> BillingSubscriptionRecord:
        with self.database.Session.begin() as session:
            record = session.get(BillingSubscriptionRecord, workspace_id)
            if record:
                return record
            now = datetime.now(UTC)
            record = BillingSubscriptionRecord(
                workspace_id=workspace_id,
                plan=self.workspace_plan(workspace_id),
                status="active",
                provider="none",
                current_period_start=now,
                current_period_end=now + timedelta(days=30),
                updated_at=now,
            )
            session.add(record)
            session.flush()
            return record

    def set_stripe_customer(self, workspace_id: str, customer_id: str) -> BillingSubscriptionRecord:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = session.get(BillingSubscriptionRecord, workspace_id)
            if not record:
                record = BillingSubscriptionRecord(
                    workspace_id=workspace_id,
                    plan="developer",
                    status="active",
                    provider="none",
                    current_period_start=now,
                    current_period_end=now + timedelta(days=30),
                    updated_at=now,
                )
                session.add(record)
            record.external_customer_id = customer_id
            record.updated_at = now
            session.flush()
            return record

    def set_subscription_plan(self, workspace_id: str, plan: str) -> BillingSubscriptionRecord:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = session.get(BillingSubscriptionRecord, workspace_id)
            if not record:
                record = BillingSubscriptionRecord(
                    workspace_id=workspace_id,
                    plan=plan,
                    status="active",
                    provider="none",
                    current_period_start=now,
                    current_period_end=now + timedelta(days=30),
                    updated_at=now,
                )
                session.add(record)
            else:
                record.plan = plan
                record.updated_at = now
            plan_record = session.get(WorkspacePlanRecord, workspace_id)
            if plan_record:
                plan_record.plan = plan
                plan_record.updated_at = now
            else:
                session.add(WorkspacePlanRecord(workspace_id=workspace_id, plan=plan, updated_at=now))
            session.flush()
            return record

    def workspace_for_billing_customer(self, customer_id: str) -> str | None:
        with self.database.Session() as session:
            record = session.scalar(
                select(BillingSubscriptionRecord).where(
                    BillingSubscriptionRecord.external_customer_id == customer_id
                )
            )
            return record.workspace_id if record else None

    def claim_stripe_event(
        self,
        event_id: str,
        event_type: str,
        *,
        stale_after_seconds: int = 300,
    ) -> Literal["claimed", "processed", "in_progress"]:
        """Claim a Stripe event while distinguishing replay from concurrency."""

        now = datetime.now(UTC)
        try:
            with self.database.Session.begin() as session:
                record = session.get(StripeEventRecord, event_id)
                if record:
                    if record.status == "processed":
                        return "processed"
                    if (
                        record.status == "processing"
                        and (now - record.updated_at).total_seconds() < stale_after_seconds
                    ):
                        return "in_progress"
                    record.event_type = event_type
                    record.status = "processing"
                    record.updated_at = now
                    record.processed_at = None
                    record.last_error = None
                    return "claimed"
                session.add(
                    StripeEventRecord(
                        event_id=event_id,
                        event_type=event_type,
                        status="processing",
                        received_at=now,
                        updated_at=now,
                    )
                )
                session.flush()
                return "claimed"
        except IntegrityError:
            # Another Lambda claimed the same event between our read and insert.
            return "in_progress"

    def complete_stripe_event(self, event_id: str, workspace_id: str | None = None) -> None:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = session.get(StripeEventRecord, event_id)
            if record:
                record.status = "processed"
                record.workspace_id = workspace_id or record.workspace_id
                record.updated_at = now
                record.processed_at = now
                record.last_error = None

    def fail_stripe_event(self, event_id: str, error: str) -> None:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = session.get(StripeEventRecord, event_id)
            if record:
                record.status = "failed"
                record.updated_at = now
                record.last_error = error[:1000]

    def sync_stripe_subscription(
        self,
        workspace_id: str,
        *,
        plan: str,
        status: str,
        customer_id: str | None,
        subscription_id: str | None,
        price_id: str | None,
        current_period_start: datetime,
        current_period_end: datetime,
        cancel_at_period_end: bool = False,
    ) -> BillingSubscriptionRecord:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = session.get(BillingSubscriptionRecord, workspace_id)
            if not record:
                record = BillingSubscriptionRecord(
                    workspace_id=workspace_id,
                    plan=plan,
                    status=status,
                    provider="stripe",
                    external_customer_id=customer_id,
                    external_subscription_id=subscription_id,
                    external_price_id=price_id,
                    cancel_at_period_end=cancel_at_period_end,
                    current_period_start=current_period_start,
                    current_period_end=current_period_end,
                    updated_at=now,
                )
                session.add(record)
            else:
                record.plan = plan
                record.status = status
                record.provider = "stripe"
                record.external_customer_id = customer_id or record.external_customer_id
                record.external_subscription_id = subscription_id or record.external_subscription_id
                record.external_price_id = price_id or record.external_price_id
                record.cancel_at_period_end = cancel_at_period_end
                record.current_period_start = current_period_start
                record.current_period_end = current_period_end
                record.updated_at = now
            plan_record = session.get(WorkspacePlanRecord, workspace_id)
            if plan_record:
                plan_record.plan = plan
                plan_record.updated_at = now
            else:
                session.add(WorkspacePlanRecord(workspace_id=workspace_id, plan=plan, updated_at=now))
            session.flush()
            return record

    def deployment(self, workspace_id: str) -> DeploymentRecord:
        with self.database.Session.begin() as session:
            record = session.get(DeploymentRecord, workspace_id)
            if record:
                return record
            now = datetime.now(UTC)
            record = DeploymentRecord(
                workspace_id=workspace_id,
                isolation_mode="shared",
                endpoint_name=None,
                region="sa-east-1",
                data_residency="sa-east-1",
                status="shared",
                updated_at=now,
            )
            session.add(record)
            session.flush()
            return record

    def set_deployment(
        self,
        workspace_id: str,
        isolation_mode: str,
        endpoint_name: str | None,
        region: str,
        data_residency: str,
    ) -> DeploymentRecord:
        now = datetime.now(UTC)
        status = "dedicated_configured" if isolation_mode == "dedicated" else "shared"
        with self.database.Session.begin() as session:
            record = session.get(DeploymentRecord, workspace_id)
            if not record:
                record = DeploymentRecord(
                    workspace_id=workspace_id,
                    isolation_mode=isolation_mode,
                    endpoint_name=endpoint_name,
                    region=region,
                    data_residency=data_residency,
                    status=status,
                    updated_at=now,
                )
                session.add(record)
            else:
                record.isolation_mode = isolation_mode
                record.endpoint_name = endpoint_name
                record.region = region
                record.data_residency = data_residency
                record.status = status
                record.updated_at = now
            session.flush()
            return record

    def save_prediction(self, prediction: dict[str, Any]) -> None:
        with self.database.Session.begin() as session:
            session.add(PredictionRecord(**prediction))

    def prediction(self, workspace_id: str, prediction_id: str) -> PredictionRecord | None:
        with self.database.Session() as session:
            return session.scalar(
                select(PredictionRecord).where(
                    PredictionRecord.workspace_id == workspace_id,
                    PredictionRecord.id == prediction_id,
                )
            )

    def impact_summary(self, workspace_id: str) -> dict[str, float | int]:
        with self.database.Session() as session:
            predictions = list(
                session.scalars(
                    select(PredictionRecord)
                    .where(PredictionRecord.workspace_id == workspace_id)
                    .order_by(PredictionRecord.score.desc())
                ).all()
            )
            outcomes = list(
                session.scalars(
                    select(OutcomeRecord).where(OutcomeRecord.workspace_id == workspace_id)
                ).all()
            )
        outcome_by_prediction = {
            outcome.prediction_id: outcome
            for outcome in outcomes
            if outcome.prediction_id is not None
        }
        labeled = [prediction for prediction in predictions if prediction.id in outcome_by_prediction]
        top_count = max(1, int(len(predictions) * 0.1)) if predictions else 0
        top_ids = {prediction.id for prediction in predictions[:top_count]}
        top_labeled = [prediction for prediction in labeled if prediction.id in top_ids]
        rest_labeled = [prediction for prediction in labeled if prediction.id not in top_ids]
        top_positive = sum(
            1 for prediction in top_labeled if _outcome_is_positive(outcome_by_prediction[prediction.id])
        )
        rest_positive = sum(
            1 for prediction in rest_labeled if _outcome_is_positive(outcome_by_prediction[prediction.id])
        )
        top_rate = top_positive / len(top_labeled) if top_labeled else 0.0
        rest_rate = rest_positive / len(rest_labeled) if rest_labeled else 0.0
        mrr = sum(_outcome_value(outcome_by_prediction[prediction.id], "mrr") for prediction in labeled)
        return {
            "predictions": len(predictions),
            "labeled_predictions": len(labeled),
            "outcomes": len(outcomes),
            "top_10_labeled": len(top_labeled),
            "top_10_positive_rate": round(top_rate, 6),
            "rest_positive_rate": round(rest_rate, 6),
            "lift": round(top_rate / rest_rate, 6) if rest_rate else 0.0,
            "mrr_attributed": round(mrr, 2),
        }

    def save_ranking_request(
        self,
        workspace_id: str,
        request_id: str,
        rankings: list[dict[str, Any]],
    ) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(RankingRequestRecord).where(
                    RankingRequestRecord.workspace_id == workspace_id,
                    RankingRequestRecord.request_id == request_id,
                )
            )
            if record:
                record.rankings = rankings
                record.created_at = datetime.now(UTC)
            else:
                session.add(
                    RankingRequestRecord(
                        workspace_id=workspace_id,
                        request_id=request_id,
                        rankings=rankings,
                        created_at=datetime.now(UTC),
                    )
                )

    def add_ranking_feedback(
        self,
        workspace_id: str,
        request_id: str,
        candidate_id: str,
        outcome: float,
        value: Any = None,
    ) -> str:
        feedback_id = str(uuid4())
        with self.database.Session.begin() as session:
            request = session.scalar(
                select(RankingRequestRecord).where(
                    RankingRequestRecord.workspace_id == workspace_id,
                    RankingRequestRecord.request_id == request_id,
                )
            )
            if request is None:
                raise ValueError("ranking request not found")
            if candidate_id not in {str(item.get("candidate_id")) for item in request.rankings}:
                raise ValueError("candidate does not belong to ranking request")
            session.add(
                RankingFeedbackRecord(
                    id=feedback_id,
                    workspace_id=workspace_id,
                    request_id=request_id,
                    candidate_id=candidate_id,
                    outcome=outcome,
                    value=value,
                    created_at=datetime.now(UTC),
                )
            )
        return feedback_id

    def ranking_metrics(self, workspace_id: str) -> dict[str, float | int]:
        with self.database.Session() as session:
            records = list(
                session.scalars(
                    select(RankingFeedbackRecord)
                    .where(RankingFeedbackRecord.workspace_id == workspace_id)
                    .order_by(RankingFeedbackRecord.created_at.asc())
                ).all()
            )
            requests = {
                request.request_id: request
                for request in session.scalars(
                    select(RankingRequestRecord).where(RankingRequestRecord.workspace_id == workspace_id)
                ).all()
            }
        positive = sum(record.outcome > 0 for record in records)
        by_request: dict[str, dict[str, float]] = {}
        for record in records:
            feedback = by_request.setdefault(record.request_id, {})
            feedback[record.candidate_id] = max(record.outcome, feedback.get(record.candidate_id, 0.0))
        ndcg_values: list[float] = []
        map_values: list[float] = []
        for request_id, feedback in by_request.items():
            request = requests.get(request_id)
            if not request:
                continue
            ordered = [float(feedback.get(str(item.get("candidate_id")), 0.0)) for item in request.rankings]
            ndcg_values.append(ndcg_at_k(ordered, min(10, len(ordered))))
            map_values.append(average_precision_at_k([int(value > 0) for value in ordered], min(10, len(ordered))))
        return {
            "feedback_count": len(records),
            "positive_count": positive,
            "positive_rate": round(positive / len(records), 6) if records else 0.0,
            "requests": len(requests),
            "ndcg_at_k": round(sum(ndcg_values) / len(ndcg_values), 6) if ndcg_values else 0.0,
            "map_at_k": round(sum(map_values) / len(map_values), 6) if map_values else 0.0,
            "value_attributed": round(sum(float(record.value or 0) for record in records if isinstance(record.value, (int, float))), 2),
        }

    def save_match_model(
        self,
        workspace_id: str,
        model_name: str,
        *,
        version: str,
        algorithm: str,
        feature_names: list[str],
        coefficients: list[float],
        intercept: float,
        metrics: dict[str, float | int],
        training_examples: int,
        trained_at: datetime,
    ) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(MatchModelRecord).where(
                    MatchModelRecord.workspace_id == workspace_id,
                    MatchModelRecord.model_name == model_name,
                )
            )
            if record:
                record.version = version
                record.algorithm = algorithm
                record.feature_names = feature_names
                record.coefficients = coefficients
                record.intercept = intercept
                record.metrics = metrics
                record.training_examples = training_examples
                record.trained_at = trained_at
                record.updated_at = datetime.now(UTC)
            else:
                session.add(
                    MatchModelRecord(
                        workspace_id=workspace_id,
                        model_name=model_name,
                        version=version,
                        algorithm=algorithm,
                        feature_names=feature_names,
                        coefficients=coefficients,
                        intercept=intercept,
                        metrics=metrics,
                        training_examples=training_examples,
                        trained_at=trained_at,
                        updated_at=datetime.now(UTC),
                    )
                )

    def get_match_model(self, workspace_id: str, model_name: str) -> MatchModelRecord | None:
        with self.database.Session() as session:
            return session.scalar(
                select(MatchModelRecord).where(
                    MatchModelRecord.workspace_id == workspace_id,
                    MatchModelRecord.model_name == model_name,
                )
            )

    def list_match_models(self, workspace_id: str) -> list[MatchModelRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(MatchModelRecord)
                    .where(MatchModelRecord.workspace_id == workspace_id)
                    .order_by(MatchModelRecord.updated_at.desc())
                ).all()
            )

    def count_match_models(self, workspace_id: str) -> int:
        with self.database.Session() as session:
            return int(
                session.scalar(
                    select(func.count(MatchModelRecord.id)).where(MatchModelRecord.workspace_id == workspace_id)
                )
                or 0
            )

    def save_match_request(
        self,
        workspace_id: str,
        request_id: str,
        model_name: str,
        profile: dict[str, Any],
        candidates: list[dict[str, Any]],
        rankings: list[dict[str, Any]],
    ) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(MatchRequestRecord).where(
                    MatchRequestRecord.workspace_id == workspace_id,
                    MatchRequestRecord.request_id == request_id,
                )
            )
            if record:
                record.model_name = model_name
                record.profile = profile
                record.candidates = candidates
                record.rankings = rankings
                record.created_at = datetime.now(UTC)
            else:
                session.add(
                    MatchRequestRecord(
                        workspace_id=workspace_id,
                        request_id=request_id,
                        model_name=model_name,
                        profile=profile,
                        candidates=candidates,
                        rankings=rankings,
                        created_at=datetime.now(UTC),
                    )
                )

    def add_match_feedback(
        self,
        workspace_id: str,
        request_id: str,
        candidate_id: str,
        outcome: float,
        value: Any = None,
    ) -> str:
        feedback_id = str(uuid4())
        with self.database.Session.begin() as session:
            request = session.scalar(
                select(MatchRequestRecord).where(
                    MatchRequestRecord.workspace_id == workspace_id,
                    MatchRequestRecord.request_id == request_id,
                )
            )
            if request is None:
                raise ValueError("match request not found")
            if candidate_id not in {str(item.get("candidate_id")) for item in request.candidates}:
                raise ValueError("candidate does not belong to match request")
            session.add(
                MatchFeedbackRecord(
                    id=feedback_id,
                    workspace_id=workspace_id,
                    request_id=request_id,
                    candidate_id=candidate_id,
                    outcome=outcome,
                    value=value,
                    created_at=datetime.now(UTC),
                )
            )
        return feedback_id

    def export_workspace(self, workspace_id: str) -> dict[str, Any]:
        models = [
            EventRecord,
            IdentityRecord,
            FeatureSnapshotRecord,
            PredictionRecord,
            OutcomeRecord,
            ModelConfigRecord,
            ModelVersionRecord,
            WebhookEndpointRecord,
            WebhookDeliveryRecord,
            UsageDailyRecord,
            SignalRecord,
            IntegrationRecord,
            BillingSubscriptionRecord,
            DeploymentRecord,
            StripeEventRecord,
            RankingFeedbackRecord,
            RankingRequestRecord,
            MatchModelRecord,
            MatchRequestRecord,
            MatchFeedbackRecord,
        ]
        with self.database.Session() as session:
            result: dict[str, Any] = {}
            for model in models:
                records = session.scalars(
                    select(model).where(model.workspace_id == workspace_id)
                ).all()
                result[model.__tablename__] = [
                    {
                        column.name: _jsonable(getattr(record, column.name))
                        for column in model.__table__.columns
                    }
                    for record in records
                ]
            workspace = session.get(WorkspaceRecord, workspace_id)
            result["workspace"] = (
                {
                    "id": workspace.id,
                    "name": workspace.name,
                    "owner_user_id": workspace.owner_user_id,
                    "created_at": _jsonable(workspace.created_at),
                }
                if workspace
                else None
            )
            result["api_keys"] = [
                {
                    column.name: _jsonable(getattr(record, column.name))
                    for column in ApiKeyRecord.__table__.columns
                    if column.name != "key_hash"
                }
                for record in session.scalars(
                    select(ApiKeyRecord).where(ApiKeyRecord.workspace_id == workspace_id)
                ).all()
            ]
        return result

    def delete_workspace(self, workspace_id: str) -> None:
        models = [
            EventRecord,
            IdentityRecord,
            FeatureSnapshotRecord,
            PredictionRecord,
            OutcomeRecord,
            ModelConfigRecord,
            ModelVersionRecord,
            WebhookEndpointRecord,
            WebhookDeliveryRecord,
            UsageDailyRecord,
            ApiKeyRecord,
            MembershipRecord,
            WorkspacePlanRecord,
            SignalRecord,
            IntegrationRecord,
            BillingSubscriptionRecord,
            DeploymentRecord,
            StripeEventRecord,
            RankingFeedbackRecord,
            RankingRequestRecord,
            MatchFeedbackRecord,
            MatchRequestRecord,
            MatchModelRecord,
            CodeFindingRecord,
            CodeScanRecord,
            CodeConnectionRecord,
            WorkspaceModuleRecord,
            WorkspaceRecord,
        ]
        with self.database.Session.begin() as session:
            for model in models:
                session.query(model).filter(model.workspace_id == workspace_id if model is not WorkspaceRecord else model.id == workspace_id).delete(synchronize_session=False)

    def get_model_config(self, workspace_id: str, model_name: str) -> dict[str, Any]:
        with self.database.Session() as session:
            record = session.scalar(
                select(ModelConfigRecord).where(
                    ModelConfigRecord.workspace_id == workspace_id,
                    ModelConfigRecord.model_name == model_name,
                )
            )
            return dict(record.config or {}) if record else {}

    def save_model_config(self, workspace_id: str, model_name: str, config: dict[str, Any]) -> None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(ModelConfigRecord).where(
                    ModelConfigRecord.workspace_id == workspace_id,
                    ModelConfigRecord.model_name == model_name,
                )
            )
            if record:
                record.config = config
                record.updated_at = datetime.now(UTC)
            else:
                session.add(
                    ModelConfigRecord(
                        workspace_id=workspace_id,
                        model_name=model_name,
                        config=config,
                        updated_at=datetime.now(UTC),
                    )
                )

    def list_workspace_modules(self, workspace_id: str) -> list[WorkspaceModuleRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(WorkspaceModuleRecord)
                    .where(WorkspaceModuleRecord.workspace_id == workspace_id)
                    .order_by(WorkspaceModuleRecord.module_key.asc())
                ).all()
            )

    def set_module_enabled(
        self,
        workspace_id: str,
        module_key: str,
        enabled: bool,
        config: dict[str, Any] | None = None,
    ) -> WorkspaceModuleRecord:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(WorkspaceModuleRecord).where(
                    WorkspaceModuleRecord.workspace_id == workspace_id,
                    WorkspaceModuleRecord.module_key == module_key,
                )
            )
            if record:
                record.enabled = enabled
                if config is not None:
                    record.config = config
                if enabled and record.activated_at is None:
                    record.activated_at = now
                record.updated_at = now
            else:
                record = WorkspaceModuleRecord(
                    workspace_id=workspace_id,
                    module_key=module_key,
                    enabled=enabled,
                    config=config or {},
                    activated_at=now if enabled else None,
                    updated_at=now,
                )
                session.add(record)
                session.flush()
            return record

    def create_code_connection(
        self,
        workspace_id: str,
        repository_url: str,
        ref: str,
        include_paths: list[str],
        consent_expires_at: datetime | None,
        token_configured: bool = False,
    ) -> CodeConnectionRecord:
        now = datetime.now(UTC)
        with self.database.Session.begin() as session:
            record = CodeConnectionRecord(
                workspace_id=workspace_id,
                repository_url=repository_url,
                ref=ref,
                include_paths=include_paths,
                consent_status="active",
                consent_expires_at=consent_expires_at,
                read_only_confirmed=True,
                token_configured=token_configured,
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            session.flush()
            return record

    def list_code_connections(self, workspace_id: str) -> list[CodeConnectionRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(CodeConnectionRecord)
                    .where(CodeConnectionRecord.workspace_id == workspace_id)
                    .order_by(CodeConnectionRecord.created_at.desc())
                ).all()
            )

    def code_connection(self, workspace_id: str, connection_id: str) -> CodeConnectionRecord | None:
        with self.database.Session() as session:
            return session.scalar(
                select(CodeConnectionRecord).where(
                    CodeConnectionRecord.workspace_id == workspace_id,
                    CodeConnectionRecord.id == connection_id,
                )
            )

    def revoke_code_connection(self, workspace_id: str, connection_id: str) -> bool:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(CodeConnectionRecord).where(
                    CodeConnectionRecord.workspace_id == workspace_id,
                    CodeConnectionRecord.id == connection_id,
                )
            )
            if not record:
                return False
            record.consent_status = "revoked"
            record.updated_at = datetime.now(UTC)
            return True

    def create_code_scan(self, workspace_id: str, connection_id: str, ref: str) -> CodeScanRecord:
        with self.database.Session.begin() as session:
            record = CodeScanRecord(
                workspace_id=workspace_id,
                connection_id=connection_id,
                status="running",
                ref=ref,
                started_at=datetime.now(UTC),
            )
            session.add(record)
            session.flush()
            return record

    def complete_code_scan(self, workspace_id: str, scan_id: str, files_scanned: int, findings_count: int) -> CodeScanRecord | None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(CodeScanRecord).where(
                    CodeScanRecord.workspace_id == workspace_id,
                    CodeScanRecord.id == scan_id,
                )
            )
            if not record:
                return None
            record.status = "indexed"
            record.files_scanned = files_scanned
            record.findings_count = findings_count
            record.completed_at = datetime.now(UTC)
            return record

    def fail_code_scan(self, workspace_id: str, scan_id: str, error: str) -> CodeScanRecord | None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(CodeScanRecord).where(
                    CodeScanRecord.workspace_id == workspace_id,
                    CodeScanRecord.id == scan_id,
                )
            )
            if not record:
                return None
            record.status = "failed"
            record.error = error[:1000]
            record.completed_at = datetime.now(UTC)
            return record

    def list_code_scans(self, workspace_id: str, limit: int = 25) -> list[CodeScanRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(CodeScanRecord)
                    .where(CodeScanRecord.workspace_id == workspace_id)
                    .order_by(CodeScanRecord.started_at.desc())
                    .limit(limit)
                ).all()
            )

    def code_scan(self, workspace_id: str, scan_id: str) -> CodeScanRecord | None:
        with self.database.Session() as session:
            return session.scalar(
                select(CodeScanRecord).where(
                    CodeScanRecord.workspace_id == workspace_id,
                    CodeScanRecord.id == scan_id,
                )
            )

    def create_code_finding(
        self,
        workspace_id: str,
        scan_id: str,
        event_name: str,
        category: str,
        file_path: str,
        line_number: int,
        language: str,
        confidence: float,
        evidence: str,
        suggested_modules: list[str],
    ) -> CodeFindingRecord:
        with self.database.Session.begin() as session:
            record = CodeFindingRecord(
                workspace_id=workspace_id,
                scan_id=scan_id,
                event_name=event_name,
                category=category,
                file_path=file_path,
                line_number=line_number,
                language=language,
                confidence=confidence,
                evidence=evidence,
                suggested_modules=suggested_modules,
                created_at=datetime.now(UTC),
            )
            session.add(record)
            session.flush()
            return record

    def list_code_findings(self, workspace_id: str, scan_id: str, limit: int = 1000) -> list[CodeFindingRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(CodeFindingRecord)
                    .where(
                        CodeFindingRecord.workspace_id == workspace_id,
                        CodeFindingRecord.scan_id == scan_id,
                    )
                    .order_by(CodeFindingRecord.file_path.asc(), CodeFindingRecord.line_number.asc())
                    .limit(limit)
                ).all()
            )

    def approve_code_finding(self, workspace_id: str, scan_id: str, finding_id: str, module_key: str) -> CodeFindingRecord | None:
        with self.database.Session.begin() as session:
            record = session.scalar(
                select(CodeFindingRecord).where(
                    CodeFindingRecord.workspace_id == workspace_id,
                    CodeFindingRecord.scan_id == scan_id,
                    CodeFindingRecord.id == finding_id,
                )
            )
            if not record:
                return None
            record.approved = True
            record.approved_module = module_key
            return record

    def activation_metrics(self, workspace_id: str, *, positive_event: str = "subscription_cancelled") -> dict[str, Any]:
        with self.database.Session() as session:
            events_count = int(session.scalar(select(func.count(EventRecord.id)).where(EventRecord.workspace_id == workspace_id)) or 0)
            predictions_count = int(session.scalar(select(func.count(PredictionRecord.id)).where(PredictionRecord.workspace_id == workspace_id)) or 0)
            outcomes_count = int(session.scalar(select(func.count(OutcomeRecord.id)).where(OutcomeRecord.workspace_id == workspace_id)) or 0)
            positive_outcomes = int(
                session.scalar(
                    select(func.count(OutcomeRecord.id)).where(
                        OutcomeRecord.workspace_id == workspace_id,
                        OutcomeRecord.outcome == positive_event,
                    )
                )
                or 0
            )
            identified_users = int(
                session.scalar(
                    select(func.count(func.distinct(EventRecord.user_id))).where(EventRecord.workspace_id == workspace_id)
                )
                or 0
            )
            predicted_users = int(
                session.scalar(
                    select(func.count(func.distinct(PredictionRecord.user_id))).where(PredictionRecord.workspace_id == workspace_id)
                )
                or 0
            )
            first_event_at = session.scalar(select(func.min(EventRecord.timestamp)).where(EventRecord.workspace_id == workspace_id))
            first_prediction_at = session.scalar(select(func.min(PredictionRecord.generated_at)).where(PredictionRecord.workspace_id == workspace_id))
        time_to_first_prediction_seconds = None
        if first_event_at is not None and first_prediction_at is not None:
            time_to_first_prediction_seconds = max(0.0, (first_prediction_at - first_event_at).total_seconds())
        return {
            "events_count": events_count,
            "predictions_count": predictions_count,
            "identified_users": identified_users,
            "predicted_users": predicted_users,
            "coverage_pct": round((predicted_users / identified_users) * 100, 2) if identified_users else 0.0,
            "first_event_at": first_event_at,
            "first_prediction_at": first_prediction_at,
            "time_to_first_prediction_seconds": time_to_first_prediction_seconds,
            "activated": events_count > 0 and predictions_count > 0,
            "positive_outcomes": positive_outcomes,
            "negative_outcomes": max(0, outcomes_count - positive_outcomes),
        }

    def register_model_version(
        self,
        workspace_id: str,
        model_name: str,
        version: str,
        artifact_uri: str,
        dataset_version: str,
        feature_version: str,
        metrics: dict[str, Any],
        status: str = "challenger",
    ) -> str:
        model_id = str(uuid4())
        with self.database.Session.begin() as session:
            existing = session.scalar(
                select(ModelVersionRecord).where(
                    ModelVersionRecord.workspace_id == workspace_id,
                    ModelVersionRecord.model_name == model_name,
                    ModelVersionRecord.version == version,
                )
            )
            if existing:
                existing.artifact_uri = artifact_uri
                existing.dataset_version = dataset_version
                existing.feature_version = feature_version
                existing.metrics = metrics
                existing.status = status
                return existing.id
            session.add(
                ModelVersionRecord(
                    id=model_id,
                    workspace_id=workspace_id,
                    model_name=model_name,
                    version=version,
                    status=status,
                    artifact_uri=artifact_uri,
                    dataset_version=dataset_version,
                    feature_version=feature_version,
                    metrics=metrics,
                    created_at=datetime.now(UTC),
                )
            )
        return model_id

    def list_model_versions(self, workspace_id: str, model_name: str) -> list[ModelVersionRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(ModelVersionRecord)
                    .where(
                        ModelVersionRecord.workspace_id == workspace_id,
                        ModelVersionRecord.model_name == model_name,
                    )
                    .order_by(ModelVersionRecord.created_at.desc())
                ).all()
            )

    def promote_model_version(self, workspace_id: str, model_name: str, version: str) -> None:
        with self.database.Session.begin() as session:
            target = session.scalar(
                select(ModelVersionRecord).where(
                    ModelVersionRecord.workspace_id == workspace_id,
                    ModelVersionRecord.model_name == model_name,
                    ModelVersionRecord.version == version,
                )
            )
            if not target:
                raise ValueError("model version does not exist")
            now = datetime.now(UTC)
            versions = session.scalars(
                select(ModelVersionRecord).where(
                    ModelVersionRecord.workspace_id == workspace_id,
                    ModelVersionRecord.model_name == model_name,
                )
            ).all()
            for model_version in versions:
                model_version.status = "production" if model_version.id == target.id else "archived"
                if model_version.id == target.id:
                    model_version.promoted_at = now
            config = session.scalar(
                select(ModelConfigRecord).where(
                    ModelConfigRecord.workspace_id == workspace_id,
                    ModelConfigRecord.model_name == model_name,
                )
            )
            if config:
                config.config = {**config.config, "production_model_version": version}
                config.updated_at = now
            else:
                session.add(
                    ModelConfigRecord(
                        workspace_id=workspace_id,
                        model_name=model_name,
                        config={"production_model_version": version},
                        updated_at=now,
                    )
                )

    def create_webhook(
        self,
        workspace_id: str,
        url: str,
        secret: str,
        event_types: list[str],
        threshold: float,
    ) -> str:
        webhook_id = str(uuid4())
        with self.database.Session.begin() as session:
            session.add(
                WebhookEndpointRecord(
                    id=webhook_id,
                    workspace_id=workspace_id,
                    url=url,
                    secret=secret,
                    event_types=event_types,
                    threshold=threshold,
                    enabled=True,
                    created_at=datetime.now(UTC),
                )
            )
        return webhook_id

    def list_webhooks(self, workspace_id: str) -> list[WebhookEndpointRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(WebhookEndpointRecord).where(
                        WebhookEndpointRecord.workspace_id == workspace_id
                    )
                ).all()
            )

    def count_webhooks(self, workspace_id: str) -> int:
        with self.database.Session() as session:
            return int(
                session.scalar(
                    select(func.count(WebhookEndpointRecord.id)).where(
                        WebhookEndpointRecord.workspace_id == workspace_id,
                        WebhookEndpointRecord.enabled.is_(True),
                    )
                )
                or 0
            )

    def webhook(self, workspace_id: str, webhook_id: str) -> WebhookEndpointRecord | None:
        with self.database.Session() as session:
            return session.scalar(
                select(WebhookEndpointRecord).where(
                    WebhookEndpointRecord.workspace_id == workspace_id,
                    WebhookEndpointRecord.id == webhook_id,
                )
            )

    def create_webhook_delivery(
        self,
        workspace_id: str,
        webhook_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        delivery_id = str(uuid4())
        with self.database.Session.begin() as session:
            session.add(
                WebhookDeliveryRecord(
                    id=delivery_id,
                    workspace_id=workspace_id,
                    webhook_id=webhook_id,
                    event_type=event_type,
                    payload=payload,
                    attempt_count=0,
                    status="pending",
                    created_at=datetime.now(UTC),
                )
            )
        return delivery_id

    def webhook_delivery(self, delivery_id: str) -> WebhookDeliveryRecord | None:
        with self.database.Session() as session:
            return session.get(WebhookDeliveryRecord, delivery_id)

    def update_webhook_delivery(
        self,
        delivery_id: str,
        *,
        attempt_count: int,
        status: str,
        next_attempt_at: datetime | None = None,
        last_error: str | None = None,
        delivered_at: datetime | None = None,
    ) -> None:
        with self.database.Session.begin() as session:
            record = session.get(WebhookDeliveryRecord, delivery_id)
            if record:
                record.attempt_count = attempt_count
                record.status = status
                record.next_attempt_at = next_attempt_at
                record.last_error = last_error
                record.delivered_at = delivered_at

    def list_webhook_deliveries(
        self, workspace_id: str, limit: int = 100
    ) -> list[WebhookDeliveryRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(WebhookDeliveryRecord)
                    .where(WebhookDeliveryRecord.workspace_id == workspace_id)
                    .order_by(WebhookDeliveryRecord.created_at.desc())
                    .limit(limit)
                ).all()
            )

    def increment_usage(self, workspace_id: str, events: int = 0, predictions: int = 0) -> None:
        today = datetime.now(UTC).date().isoformat()
        with self.database.Session.begin() as session:
            values = {
                "workspace_id": workspace_id,
                "usage_date": today,
                "events_count": events,
                "predictions_count": predictions,
            }
            dialect = self.database.engine.dialect.name
            if dialect == "postgresql":
                statement = postgres_insert(UsageDailyRecord).values(**values)
            elif dialect == "sqlite":
                statement = sqlite_insert(UsageDailyRecord).values(**values)
            else:
                record = session.scalar(
                    select(UsageDailyRecord)
                    .where(
                        UsageDailyRecord.workspace_id == workspace_id,
                        UsageDailyRecord.usage_date == today,
                    )
                    .with_for_update()
                )
                if record:
                    record.events_count += events
                    record.predictions_count += predictions
                else:
                    session.add(UsageDailyRecord(**values))
                return
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=["workspace_id", "usage_date"],
                    set_={
                        "events_count": UsageDailyRecord.events_count + events,
                        "predictions_count": UsageDailyRecord.predictions_count + predictions,
                    },
                )
            )

    def usage(
        self,
        workspace_id: str,
        *,
        period_start: datetime | None = None,
        period_end: datetime | None = None,
    ) -> dict[str, int]:
        with self.database.Session() as session:
            filters = [UsageDailyRecord.workspace_id == workspace_id]
            if period_start is not None:
                filters.append(UsageDailyRecord.usage_date >= period_start.date().isoformat())
            if period_end is not None:
                filters.append(UsageDailyRecord.usage_date < period_end.date().isoformat())
            events = session.scalar(
                select(func.coalesce(func.sum(UsageDailyRecord.events_count), 0)).where(*filters)
            )
            predictions = session.scalar(
                select(func.coalesce(func.sum(UsageDailyRecord.predictions_count), 0)).where(*filters)
            )
            return {"events": int(events or 0), "predictions": int(predictions or 0)}

    def workspace_plan(self, workspace_id: str) -> str:
        with self.database.Session() as session:
            record = session.get(WorkspacePlanRecord, workspace_id)
            return record.plan if record else "developer"

    def set_workspace_plan(self, workspace_id: str, plan: str) -> None:
        with self.database.Session.begin() as session:
            record = session.get(WorkspacePlanRecord, workspace_id)
            if record:
                record.plan = plan
                record.updated_at = datetime.now(UTC)
            else:
                session.add(
                    WorkspacePlanRecord(
                        workspace_id=workspace_id,
                        plan=plan,
                        updated_at=datetime.now(UTC),
                    )
                )

    def recent_predictions(
        self, workspace_id: str, limit: int = 100, model_name: str = "churn"
    ) -> list[PredictionRecord]:
        with self.database.Session() as session:
            return list(
                session.scalars(
                    select(PredictionRecord)
                    .where(
                        PredictionRecord.workspace_id == workspace_id,
                        PredictionRecord.model_name == model_name,
                    )
                    .order_by(PredictionRecord.generated_at.desc())
                    .limit(limit)
                ).all()
            )

    def prediction_counts(self, workspace_id: str) -> dict[str, int]:
        with self.database.Session() as session:
            latest = (
                select(
                    PredictionRecord.risk.label("risk"),
                    func.row_number()
                    .over(
                        partition_by=PredictionRecord.user_id,
                        order_by=(PredictionRecord.generated_at.desc(), PredictionRecord.id.desc()),
                    )
                    .label("row_number"),
                )
                .where(
                    PredictionRecord.workspace_id == workspace_id,
                    PredictionRecord.model_name == "churn",
                )
                .subquery()
            )
            grouped = session.execute(
                select(latest.c.risk, func.count())
                .where(latest.c.row_number == 1)
                .group_by(latest.c.risk)
            ).all()
            counts = {"high": 0, "medium": 0, "low": 0}
            for risk, count in grouped:
                if risk in counts:
                    counts[risk] = int(count)
            counts["total"] = sum(counts.values())
            return counts

    def churn_risk_drivers(self, workspace_id: str) -> dict[str, Any]:
        with self.database.Session() as session:
            latest = (
                select(
                    PredictionRecord.user_id.label("user_id"),
                    PredictionRecord.risk.label("risk"),
                    PredictionRecord.reasons.label("reasons"),
                    func.row_number()
                    .over(
                        partition_by=PredictionRecord.user_id,
                        order_by=(PredictionRecord.generated_at.desc(), PredictionRecord.id.desc()),
                    )
                    .label("row_number"),
                )
                .where(
                    PredictionRecord.workspace_id == workspace_id,
                    PredictionRecord.model_name == "churn",
                )
                .subquery()
            )
            rows = session.execute(
                select(latest.c.user_id, latest.c.reasons).where(
                    latest.c.row_number == 1,
                    latest.c.risk == "high",
                )
            ).all()

        users = len(rows)
        aggregated: dict[str, dict[str, Any]] = {}
        for _, reasons in rows:
            seen_features: set[str] = set()
            for reason in reasons or []:
                feature = str(reason.get("feature") or "unknown")
                if feature in seen_features:
                    continue
                seen_features.add(feature)
                bucket = aggregated.setdefault(
                    feature,
                    {"users": 0, "impact": 0.0, "examples": []},
                )
                bucket["users"] += 1
                bucket["impact"] += float(reason.get("impact") or 0)
                explanation = str(reason.get("explanation") or "").strip()
                if explanation and explanation not in bucket["examples"] and len(bucket["examples"]) < 3:
                    bucket["examples"].append(explanation)

        drivers = [
            {
                "feature": feature,
                "users": values["users"],
                "share": values["users"] / users if users else 0.0,
                "average_impact": values["impact"] / values["users"] if values["users"] else 0.0,
                "examples": values["examples"],
            }
            for feature, values in aggregated.items()
        ]
        drivers.sort(key=lambda item: (item["users"], item["average_impact"]), reverse=True)
        return {"risk": "high", "users": users, "drivers": drivers}

    def users_with_predictions(self, workspace_id: str) -> int:
        with self.database.Session() as session:
            result = session.scalar(
                select(func.count(func.distinct(PredictionRecord.user_id))).where(
                    PredictionRecord.workspace_id == workspace_id,
                    PredictionRecord.model_name == "churn",
                )
            )
            return int(result or 0)

    def reset(self) -> None:
        Base.metadata.drop_all(self.database.engine)
        self.database.create_all()
