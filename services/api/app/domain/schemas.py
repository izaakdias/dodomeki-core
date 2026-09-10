from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventIn(APIModel):
    event_id: str = Field(default_factory=lambda: f"evt_{uuid4().hex}", min_length=1, max_length=256)
    user_id: str = Field(min_length=1, max_length=256)
    event: str = Field(min_length=1, max_length=256)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    properties: dict[str, Any] = Field(default_factory=dict)

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class EventAccepted(APIModel):
    event_id: str
    status: Literal["accepted", "duplicate"] = "accepted"


class EventBatchIn(APIModel):
    events: list[EventIn] = Field(min_length=1, max_length=100)


class EventBatchItem(APIModel):
    event_id: str
    status: Literal["accepted", "duplicate", "invalid", "quota_exceeded"]
    detail: str | None = None


class EventBatchAccepted(APIModel):
    status: Literal["accepted"] = "accepted"
    items: list[EventBatchItem]


class IdentifyIn(APIModel):
    user_id: str = Field(min_length=1, max_length=256)
    traits: dict[str, Any] = Field(default_factory=dict)


class IdentifyAccepted(APIModel):
    user_id: str
    status: Literal["accepted"] = "accepted"


class OutcomeIn(APIModel):
    user_id: str = Field(min_length=1, max_length=256)
    outcome: str = Field(min_length=1, max_length=256)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    prediction_id: UUID | None = None
    value: Any | None = None


class OutcomeAccepted(APIModel):
    outcome_id: UUID
    status: Literal["accepted"] = "accepted"


class PredictionReason(APIModel):
    feature: str
    impact: float
    explanation: str


class ChurnPrediction(APIModel):
    prediction_id: UUID = Field(default_factory=uuid4)
    workspace_id: str
    user_id: str
    prediction: Literal["churn"] = "churn"
    score: float = Field(ge=0, le=1)
    risk: Literal["low", "medium", "high"]
    engine_state: Literal["cold_start", "baseline", "training", "production", "data_insufficient"]
    model_version: str
    reasons: list[PredictionReason]
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ConversionPrediction(APIModel):
    prediction_id: UUID = Field(default_factory=uuid4)
    workspace_id: str
    user_id: str
    prediction: Literal["conversion"] = "conversion"
    score: float = Field(ge=0, le=1)
    intent: Literal["low", "medium", "high"]
    engine_state: Literal["cold_start", "baseline", "training", "production", "data_insufficient"]
    model_version: str
    reasons: list[PredictionReason]
    action: str | None = None
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class LTVPrediction(APIModel):
    prediction_id: UUID = Field(default_factory=uuid4)
    workspace_id: str
    user_id: str
    prediction: Literal["ltv"] = "ltv"
    predicted_ltv: float = Field(ge=0)
    currency: str = Field(default="BRL", min_length=3, max_length=3)
    horizon_days: int = Field(default=365, ge=1, le=3650)
    confidence: float = Field(ge=0, le=1)
    engine_state: Literal["cold_start", "baseline", "training", "production", "data_insufficient"]
    model_version: str
    reasons: list[PredictionReason]
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NextBestAction(APIModel):
    signal_id: UUID = Field(default_factory=uuid4)
    workspace_id: str
    user_id: str
    action: str
    priority: Literal["low", "medium", "high"]
    confidence: float = Field(ge=0, le=1)
    engine_state: Literal["cold_start", "baseline", "training", "production", "data_insufficient"]
    model_version: str
    triggered_by: list[str]
    rationale: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Anomaly(APIModel):
    feature: str
    value: float
    expected: float
    z_score: float
    severity: Literal["warning", "critical"]
    explanation: str


class AnomalyResponse(APIModel):
    signal_id: UUID = Field(default_factory=uuid4)
    workspace_id: str
    user_id: str
    status: Literal["normal", "anomalous"]
    anomalies: list[Anomaly]
    model_version: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ModelSummary(APIModel):
    name: str
    version: str
    status: Literal["baseline", "training", "production"]
    trained_at: datetime | None = None


class ModelVersionSummary(APIModel):
    model_name: str
    version: str
    status: Literal["challenger", "production", "archived"]
    artifact_uri: str
    dataset_version: str
    feature_version: str
    metrics: dict[str, Any]
    trained_at: datetime
    promoted_at: datetime | None = None


class ModelVersionRegisterIn(APIModel):
    version: str = Field(min_length=1, max_length=128)
    artifact_uri: str = Field(min_length=1, max_length=2048)
    dataset_version: str = Field(min_length=1, max_length=128)
    feature_version: str = Field(min_length=1, max_length=128)
    metrics: dict[str, Any] = Field(default_factory=dict)


class ChurnConfig(APIModel):
    label_type: Literal["event", "inactivity"] = "event"
    positive_event: str = Field(default="subscription_cancelled", min_length=1, max_length=256)
    prediction_window_days: int = Field(default=30, ge=1, le=365)
    minimum_activity_days: int = Field(default=7, ge=0, le=365)


class ConversionConfig(APIModel):
    label_type: Literal["event", "window"] = "event"
    positive_event: str = Field(default="subscription_started", min_length=1, max_length=256)
    prediction_window_days: int = Field(default=14, ge=1, le=365)
    action_by_intent: dict[str, str] = Field(
        default_factory=lambda: {
            "high": "send_personalized_offer",
            "medium": "invite_to_demo",
            "low": "continue_nurture",
        }
    )


class ActionConfig(APIModel):
    actions: dict[str, str] = Field(
        default_factory=lambda: {
            "churn_high": "retention_outreach",
            "conversion_high": "send_personalized_offer",
            "inactive": "reactivation_message",
            "engagement": "product_education",
        }
    )
    execution_mode: Literal["recommendation", "webhook"] = "recommendation"
    cooldown_minutes: int = Field(default=1440, ge=1, le=10080)


class LTVConfig(APIModel):
    horizon_days: int = Field(default=365, ge=1, le=3650)
    currency: Literal["BRL", "USD", "EUR"] = "BRL"
    revenue_event: str = Field(default="payment_succeeded", min_length=1, max_length=256)
    revenue_property: str = Field(default="mrr", min_length=1, max_length=128)
    default_monthly_value: float = Field(default=0.0, ge=0, le=10_000_000)


class AnomalyConfig(APIModel):
    minimum_cohort_size: int = Field(default=20, ge=3, le=100_000)
    z_score_threshold: float = Field(default=3.0, ge=1.0, le=10.0)
    lookback_days: int = Field(default=30, ge=1, le=365)
    enabled_features: list[str] = Field(default_factory=list, max_length=50)


class ModuleToggleIn(APIModel):
    enabled: bool


class ModuleSummary(APIModel):
    key: str
    name: str
    description: str
    availability: Literal["active", "available", "beta", "locked"]
    enabled: bool
    prerequisites: list[str]
    parameters: list[str]


class ActivationMetrics(APIModel):
    events_count: int
    predictions_count: int
    identified_users: int
    predicted_users: int
    coverage_pct: float
    first_event_at: datetime | None = None
    first_prediction_at: datetime | None = None
    time_to_first_prediction_seconds: float | None = None
    activated: bool
    positive_outcomes: int
    negative_outcomes: int
    required_positive_outcomes: int
    required_negative_outcomes: int
    training_progress_pct: float
    training_ready: bool


class CodeConnectionCreateIn(APIModel):
    provider: Literal["github"] = "github"
    repository_url: str = Field(min_length=19, max_length=2048)
    ref: str = Field(default="main", min_length=1, max_length=256)
    include_paths: list[str] = Field(default_factory=list, max_length=32)
    consent_expires_at: datetime | None = None
    read_only_consent: bool = False


class CodeConnectionSummary(APIModel):
    connection_id: UUID
    provider: str
    repository_url: str
    ref: str
    include_paths: list[str]
    consent_status: Literal["active", "revoked", "expired"]
    consent_expires_at: datetime | None = None
    read_only_confirmed: bool
    token_configured: bool
    created_at: datetime
    updated_at: datetime


class CodeScanCreateIn(APIModel):
    connection_id: UUID
    access_token: str | None = Field(default=None, min_length=20, max_length=4096)


class CodeScanSummary(APIModel):
    scan_id: UUID
    connection_id: UUID
    status: Literal["running", "indexed", "failed"]
    ref: str
    files_scanned: int
    findings_count: int
    error: str | None = None
    started_at: datetime
    completed_at: datetime | None = None


class CodeFindingSummary(APIModel):
    finding_id: UUID
    scan_id: UUID
    event_name: str
    category: str
    file_path: str
    line_number: int
    language: str
    confidence: float
    evidence: str
    suggested_modules: list[str]
    approved_module: str | None = None
    approved: bool


class CodeFindingApprovalIn(APIModel):
    module_key: Literal["churn", "conversion", "ltv", "event_discovery"]


class WebhookCreateIn(APIModel):
    url: str = Field(min_length=8, max_length=2048)
    event_types: list[str] = Field(default_factory=lambda: ["churn.high"], min_length=1)
    threshold: float = Field(default=0.8, ge=0, le=1)


class WebhookCreated(APIModel):
    webhook_id: UUID
    url: str
    event_types: list[str]
    threshold: float
    secret: str


class WebhookSummary(APIModel):
    webhook_id: UUID
    url: str
    event_types: list[str]
    threshold: float
    enabled: bool


class WebhookDeliverySummary(APIModel):
    delivery_id: UUID
    webhook_id: UUID
    event_type: str
    status: Literal["pending", "delivered", "retrying", "dead_letter"]
    attempt_count: int
    last_error: str | None = None
    created_at: datetime
    delivered_at: datetime | None = None


class UsageSummary(APIModel):
    plan: Literal["developer", "starter", "growth", "scale"]
    events: int
    predictions: int
    event_limit: int
    prediction_limit: int
    user_count: int = 0
    user_limit: int = 0
    integration_count: int = 0
    integration_limit: int = 0
    retention_days: int = 30


class PredictionSummary(APIModel):
    prediction_id: UUID
    user_id: str
    score: float
    risk: Literal["low", "medium", "high"]
    model_version: str
    generated_at: datetime


class DashboardSummary(APIModel):
    users_analyzed: int
    predictions: int
    high_risk: int
    medium_risk: int
    low_risk: int
    engine_state: Literal["cold_start", "baseline", "training", "production", "data_insufficient"]


class ChurnRiskDriver(APIModel):
    feature: str
    users: int
    share: float = Field(ge=0, le=1)
    average_impact: float
    examples: list[str] = Field(default_factory=list)


class ChurnRiskDrivers(APIModel):
    risk: Literal["high"] = "high"
    users: int
    drivers: list[ChurnRiskDriver]


class ImpactSummary(APIModel):
    predictions: int
    labeled_predictions: int
    outcomes: int
    top_10_labeled: int
    top_10_positive_rate: float
    rest_positive_rate: float
    lift: float
    mrr_attributed: float


class DriftFeature(APIModel):
    psi: float
    status: Literal["stable", "drift"]


class DriftSummary(APIModel):
    features: dict[str, DriftFeature]
    drifted_features: int
    status: Literal["stable", "drift"]


class RankIn(APIModel):
    request_id: str = Field(default_factory=lambda: f"rank_{uuid4().hex}", min_length=1, max_length=128)
    context: dict[str, Any] = Field(default_factory=dict)
    candidates: list[dict[str, Any]] = Field(min_length=1, max_length=500)
    limit: int = Field(default=50, ge=1, le=500)
    exploration_epsilon: float = Field(default=0.0, ge=0.0, le=0.2)


class RankedCandidate(APIModel):
    candidate_id: str
    rank: int
    score: float = Field(ge=0, le=1)
    reasons: list[PredictionReason]


class RankResponse(APIModel):
    request_id: str
    model_version: str
    results: list[RankedCandidate]
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RankFeedbackIn(APIModel):
    request_id: str = Field(min_length=1, max_length=128)
    candidate_id: str = Field(min_length=1, max_length=256)
    outcome: float = Field(ge=0)
    value: Any | None = None


class RankFeedbackAccepted(APIModel):
    feedback_id: UUID
    status: Literal["accepted"] = "accepted"


class RankingMetrics(APIModel):
    feedback_count: int
    positive_count: int
    positive_rate: float
    requests: int
    ndcg_at_k: float
    map_at_k: float
    value_attributed: float


class MatchTrainingExample(APIModel):
    profile: dict[str, Any] = Field(default_factory=dict)
    candidate: dict[str, Any] = Field(default_factory=dict)
    label: float = Field(ge=0, le=1)


class MatchTrainIn(APIModel):
    model_name: str = Field(default="default", min_length=1, max_length=128)
    examples: list[MatchTrainingExample] = Field(min_length=4, max_length=10_000)


class MatchTrainResponse(APIModel):
    model_name: str
    model_version: str
    algorithm: str
    status: Literal["trained"] = "trained"
    training_examples: int
    metrics: dict[str, float | int]
    trained_at: datetime


class MatchCandidateIn(APIModel):
    candidate_id: str = Field(min_length=1, max_length=256)
    profile: dict[str, Any] = Field(default_factory=dict)


class MatchIn(APIModel):
    request_id: str = Field(default_factory=lambda: f"match_{uuid4().hex}", min_length=1, max_length=128)
    model_name: str = Field(default="default", min_length=1, max_length=128)
    profile: dict[str, Any] = Field(default_factory=dict)
    candidates: list[MatchCandidateIn] = Field(min_length=1, max_length=500)
    limit: int = Field(default=50, ge=1, le=500)


class MatchedCandidate(APIModel):
    candidate_id: str
    rank: int
    score: float = Field(ge=0, le=1)
    reasons: list[PredictionReason]


class MatchResponse(APIModel):
    request_id: str
    model_name: str
    model_version: str
    mode: Literal["baseline", "trained"]
    results: list[MatchedCandidate]
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MatchFeedbackIn(APIModel):
    request_id: str = Field(min_length=1, max_length=128)
    candidate_id: str = Field(min_length=1, max_length=256)
    outcome: float = Field(ge=0, le=1)
    value: Any | None = None


class MatchFeedbackAccepted(APIModel):
    feedback_id: UUID
    status: Literal["accepted"] = "accepted"


class MatchModelSummary(APIModel):
    model_name: str
    model_version: str
    algorithm: str
    training_examples: int
    metrics: dict[str, float | int]
    trained_at: datetime


class IntegrationCreateIn(APIModel):
    provider: Literal[
        "generic_webhook",
        "segment",
        "rudderstack",
        "posthog",
        "stripe",
        "hubspot",
        "sentry",
        "himetrica",
    ]
    name: str = Field(min_length=2, max_length=128)
    config: dict[str, Any] = Field(default_factory=dict)
    secret: str | None = Field(default=None, min_length=8, max_length=4096)


class IntegrationSummary(APIModel):
    integration_id: UUID
    provider: str
    name: str
    config: dict[str, Any]
    secret_configured: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


class IntegrationTestResponse(APIModel):
    integration_id: UUID
    status: Literal["ready", "disabled"]
    detail: str


class IntegrationTestIn(APIModel):
    secret: str | None = Field(default=None, min_length=8, max_length=4096)


class IntegrationSyncIn(APIModel):
    secret: str | None = Field(default=None, min_length=8, max_length=4096)
    cursor: str | None = Field(default=None, max_length=2048)
    limit: int = Field(default=100, ge=1, le=100)


class IntegrationSyncResponse(APIModel):
    integration_id: UUID
    provider: Literal[
        "generic_webhook",
        "segment",
        "rudderstack",
        "posthog",
        "stripe",
        "hubspot",
        "sentry",
        "himetrica",
    ]
    status: Literal["completed", "unsupported", "disabled"]
    imported: int = 0
    skipped: int = 0
    next_cursor: str | None = None
    detail: str


class IntegrationDispatchIn(APIModel):
    events: list[EventIn] = Field(min_length=1, max_length=100)
    secret: str | None = Field(default=None, min_length=8, max_length=4096)


class IntegrationDispatchResponse(APIModel):
    integration_id: UUID
    provider: Literal["generic_webhook", "posthog", "segment", "rudderstack", "hubspot", "himetrica"]
    dispatched: int
    detail: str


class IntegrationWebhookResponse(APIModel):
    integration_id: UUID
    provider: str
    status: Literal["accepted", "duplicate", "ignored"]
    imported: int = 0
    skipped: int = 0
    detail: str


class BillingSubscriptionSummary(APIModel):
    workspace_id: str
    plan: Literal["developer", "starter", "growth", "scale"]
    status: Literal["active", "trialing", "past_due", "canceled"]
    provider: Literal["none", "stripe"]
    current_period_start: datetime
    current_period_end: datetime
    billing_enabled: bool
    cancel_at_period_end: bool = False


class BillingCheckoutIn(APIModel):
    plan: Literal["starter", "growth", "scale"]


class BillingCheckoutResponse(APIModel):
    session_id: str
    checkout_url: str


class BillingPortalResponse(APIModel):
    portal_url: str


class BillingWebhookResponse(APIModel):
    status: Literal["accepted", "ignored", "duplicate"]


class BillingPlanUpdateIn(APIModel):
    plan: Literal["developer", "starter", "growth", "scale"]


class DeploymentUpdateIn(APIModel):
    isolation_mode: Literal["shared", "dedicated"] = "shared"
    endpoint_name: str | None = Field(default=None, max_length=256)
    region: str = Field(default="sa-east-1", min_length=5, max_length=64)
    data_residency: str = Field(default="sa-east-1", min_length=5, max_length=64)


class DeploymentSummary(APIModel):
    workspace_id: str
    isolation_mode: Literal["shared", "dedicated"]
    endpoint_name: str | None
    region: str
    data_residency: str
    status: str


class OnboardingStatus(APIModel):
    events_received: int
    predictions_generated: int
    has_churn_config: bool
    engine_state: Literal["cold_start", "baseline", "training", "production", "data_insufficient"]


class WorkspaceCreateIn(APIModel):
    name: str = Field(min_length=2, max_length=256)


class WorkspaceSummary(APIModel):
    workspace_id: str
    name: str
    role: Literal["owner", "admin", "member"]


class APIKeyCreateIn(APIModel):
    name: str = Field(default="default", min_length=1, max_length=256)


class APIKeyCreated(APIModel):
    workspace_id: str
    name: str
    key: str
    prefix: str
    warning: str = "Store this key now; it will not be shown again."


class APIKeySummary(APIModel):
    key_id: UUID
    name: str
    prefix: str
    revoked: bool
    created_at: datetime
    last_used_at: datetime | None = None


class AuthSignupIn(APIModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=12, max_length=128)


class AuthSignupResponse(APIModel):
    user_sub: str | None = None
    confirmed: bool
    code_delivery: dict[str, Any] | None = None


class AuthConfigResponse(APIModel):
    signup_mode: Literal["open", "waitlist"]


class AuthWaitlistResponse(APIModel):
    status: Literal["waitlisted"] = "waitlisted"


class AuthConfirmIn(APIModel):
    email: str = Field(min_length=5, max_length=320)
    code: str = Field(min_length=4, max_length=32)


class AuthMessage(APIModel):
    status: Literal["confirmed", "sent"]
    code_delivery: dict[str, Any] | None = None


class AuthLoginIn(APIModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class AuthEmailIn(APIModel):
    email: str = Field(min_length=5, max_length=320)


class AuthRefreshIn(APIModel):
    refresh_token: str = Field(min_length=1, max_length=4096)


class AuthForgotConfirmIn(APIModel):
    email: str = Field(min_length=5, max_length=320)
    code: str = Field(min_length=4, max_length=32)
    password: str = Field(min_length=12, max_length=128)


class AuthTokens(APIModel):
    access_token: str | None = None
    id_token: str | None = None
    refresh_token: str | None = None
    expires_in: int | None = None
    token_type: str | None = None
    challenge: str | None = None
    session: str | None = None


class MeResponse(APIModel):
    user_id: str
    workspaces: list[WorkspaceSummary]


class OnboardingBootstrapResponse(APIModel):
    workspace: WorkspaceSummary
    api_key: APIKeyCreated


class HealthResponse(APIModel):
    status: Literal["ok"] = "ok"
    environment: str


class ReadinessResponse(APIModel):
    status: Literal["ready", "not_ready"]
    environment: str
    checks: dict[str, str]
