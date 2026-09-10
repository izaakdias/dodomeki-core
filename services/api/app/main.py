import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ml.actions.baseline import recommend_action
from ml.anomaly.baseline import detect_anomalies
from ml.churn.baseline import score_baseline
from ml.churn.drift import feature_drift_report
from ml.churn.features import build_features
from ml.conversion.baseline import score_conversion
from ml.ltv.baseline import score_ltv
from ml.matching.model import MatchModel, fit_match_model, score_pair
from ml.ranking.baseline import rank_candidates
from services.cloud.adapters import DynamoDBFeatureStore, S3EventLakeWriter
from services.cloud.cognito import CognitoAuthClient, CognitoAuthError
from services.cloud.email import EmailDeliveryError, SesEmailClient
from services.cloud.integration_secrets import (
    decrypt_integration_secret,
    encrypt_integration_secret,
)
from services.cloud.sagemaker import SageMakerChurnScorer, SageMakerInferenceError
from services.cloud.secrets import resolve_secret_string
from services.cloud.stripe import StripeClient, StripeError, unix_datetime, verify_webhook_signature
from services.integrations import (
    ADAPTERS,
    AdapterError,
    AdapterEvent,
    build_adapter,
    normalize_provider_events,
)
from services.webhook_worker.security import WebhookURLValidationError, validate_webhook_url

from .code_discovery import (
    RepositoryScanError,
    scan_github_repository,
    validate_github_repository_url,
)
from .config import get_settings
from .database_url import resolve_database_url
from .dependencies import admin_user_id, control_repository, workspace_from_api_key
from .domain.database import Database
from .domain.repositories import SQLAlchemyEventRepository, StoredEvent, StoredOutcome
from .domain.schemas import (
    ActionConfig,
    ActivationMetrics,
    Anomaly,
    AnomalyConfig,
    AnomalyResponse,
    APIKeyCreated,
    APIKeyCreateIn,
    APIKeySummary,
    AuthConfigResponse,
    AuthConfirmIn,
    AuthEmailIn,
    AuthForgotConfirmIn,
    AuthLoginIn,
    AuthMessage,
    AuthRefreshIn,
    AuthSignupIn,
    AuthSignupResponse,
    AuthTokens,
    AuthWaitlistResponse,
    BillingCheckoutIn,
    BillingCheckoutResponse,
    BillingPlanUpdateIn,
    BillingPortalResponse,
    BillingSubscriptionSummary,
    BillingWebhookResponse,
    ChurnConfig,
    ChurnPrediction,
    ChurnRiskDrivers,
    CodeConnectionCreateIn,
    CodeConnectionSummary,
    CodeFindingApprovalIn,
    CodeFindingSummary,
    CodeScanCreateIn,
    CodeScanSummary,
    ConversionConfig,
    ConversionPrediction,
    DashboardSummary,
    DeploymentSummary,
    DeploymentUpdateIn,
    DriftSummary,
    EventAccepted,
    EventBatchAccepted,
    EventBatchIn,
    EventBatchItem,
    EventIn,
    HealthResponse,
    IdentifyAccepted,
    IdentifyIn,
    ImpactSummary,
    IntegrationCreateIn,
    IntegrationDispatchIn,
    IntegrationDispatchResponse,
    IntegrationSummary,
    IntegrationSyncIn,
    IntegrationSyncResponse,
    IntegrationTestIn,
    IntegrationTestResponse,
    IntegrationWebhookResponse,
    LTVConfig,
    LTVPrediction,
    MatchedCandidate,
    MatchFeedbackAccepted,
    MatchFeedbackIn,
    MatchIn,
    MatchModelSummary,
    MatchResponse,
    MatchTrainIn,
    MatchTrainResponse,
    MeResponse,
    ModelSummary,
    ModelVersionRegisterIn,
    ModelVersionSummary,
    ModuleSummary,
    ModuleToggleIn,
    NextBestAction,
    OnboardingBootstrapResponse,
    OnboardingStatus,
    OutcomeAccepted,
    OutcomeIn,
    PredictionReason,
    PredictionSummary,
    RankFeedbackAccepted,
    RankFeedbackIn,
    RankIn,
    RankingMetrics,
    RankResponse,
    ReadinessResponse,
    UsageSummary,
    WebhookCreated,
    WebhookCreateIn,
    WebhookDeliverySummary,
    WebhookSummary,
    WorkspaceCreateIn,
    WorkspaceSummary,
)
from .modules import MODULE_CATALOG, get_module_definition
from .privacy import find_sensitive_config_key, redact_sensitive_config, validate_no_known_pii
from .queue import SQSQueuePublisher, WebhookQueuePublisher

logger = logging.getLogger(__name__)
settings = get_settings()
database = Database(
    resolve_database_url(
        settings.database_url,
        settings.database_secret_arn,
        settings.aws_region,
        settings.database_host,
        settings.database_port,
        settings.database_name,
    )
)
repository = SQLAlchemyEventRepository(
    database,
    auto_create=settings.environment in {"local", "development", "ci"},
)
event_queue = (
    SQSQueuePublisher(settings.event_queue_url, settings.aws_region)
    if settings.event_queue_url
    else None
)
webhook_queue = (
    WebhookQueuePublisher(settings.webhook_queue_url, settings.aws_region)
    if settings.webhook_queue_url
    else None
)
event_lake = (
    S3EventLakeWriter(
        settings.events_bucket,
        settings.aws_region,
        kms_key_id=settings.events_kms_key_id,
    )
    if settings.events_bucket
    else None
)
online_features = (
    DynamoDBFeatureStore(settings.features_table_name, settings.aws_region)
    if settings.features_table_name
    else None
)
cognito_auth = (
    CognitoAuthClient(settings.cognito_client_id, settings.aws_region)
    if settings.cognito_client_id
    else None
)
email_client = (
    SesEmailClient(
        settings.email_from_address,
        settings.aws_region,
        reply_to_address=settings.email_reply_to_address,
    )
    if settings.email_from_address
    else None
)
sagemaker_churn = (
    SageMakerChurnScorer(settings.sagemaker_endpoint_name, settings.aws_region)
    if settings.sagemaker_endpoint_name
    else None
)

app = FastAPI(title=settings.api_title, version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_allowed_origins.split(",") if origin.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def observability_middleware(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID") or uuid4().hex
    started = time.perf_counter()
    response = None
    try:
        response = await call_next(request)
        return response
    finally:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        status_code = response.status_code if response is not None else 500
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "correlation_id": correlation_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "latency_ms": elapsed_ms,
                    "environment": settings.environment,
                },
                separators=(",", ":"),
            )
        )
        if response is not None:
            response.headers["X-Correlation-ID"] = correlation_id

PLAN_LIMITS = {
    "developer": {"events": 50_000, "predictions": 1_000, "webhooks": 3, "users": 1_000, "integrations": 1, "models": 2, "retention_days": 30},
    "starter": {"events": 500_000, "predictions": 25_000, "webhooks": 10, "users": 10_000, "integrations": 3, "models": 5, "retention_days": 90},
    "growth": {"events": 5_000_000, "predictions": 250_000, "webhooks": 50, "users": 100_000, "integrations": 10, "models": 20, "retention_days": 365},
    "scale": {"events": 20_000_000, "predictions": 1_000_000, "webhooks": 200, "users": 1_000_000, "integrations": 50, "models": 100, "retention_days": 730},
}

MODEL_RUNTIME_VERSIONS = {
    "conversion": "conversion_baseline_v0",
    "ltv": "ltv_baseline_v0",
    "actions": "next_best_action_rules_v0",
    "anomalies": "anomaly_cohort_zscore_v0",
    "ranking": "ranking_baseline_v0",
}


def _cognito_or_503() -> CognitoAuthClient:
    if cognito_auth is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cognito authentication is not configured",
        )
    return cognito_auth


def _raise_auth_error(exc: CognitoAuthError) -> None:
    status_by_code = {
        "UsernameExistsException": status.HTTP_409_CONFLICT,
        "NotAuthorizedException": status.HTTP_401_UNAUTHORIZED,
        "UserNotConfirmedException": status.HTTP_403_FORBIDDEN,
        "UserNotFoundException": status.HTTP_404_NOT_FOUND,
        "TooManyRequestsException": status.HTTP_429_TOO_MANY_REQUESTS,
        "LimitExceededException": status.HTTP_429_TOO_MANY_REQUESTS,
        "CodeMismatchException": status.HTTP_400_BAD_REQUEST,
        "ExpiredCodeException": status.HTTP_400_BAD_REQUEST,
        "InvalidPasswordException": status.HTTP_400_BAD_REQUEST,
        "InvalidParameterException": status.HTTP_400_BAD_REQUEST,
    }
    raise HTTPException(
        status_code=status_by_code.get(exc.code, status.HTTP_400_BAD_REQUEST),
        detail=str(exc),
    ) from exc


def _auth_signup_mode() -> str:
    configured = settings.auth_signup_mode.strip().lower()
    if configured in {"open", "waitlist", "allowlist"}:
        return configured
    # A malformed production setting must fail closed. Local development keeps
    # the historical open behavior so a missing optional variable is harmless.
    return "waitlist" if settings.environment == "production" else "open"


def _auth_signup_allowed(email: str) -> bool:
    mode = _auth_signup_mode()
    if mode == "open":
        return True
    allowed = {
        item.strip().lower()
        for item in settings.auth_signup_allowed_emails.split(",")
        if item.strip()
    }
    return mode == "allowlist" and email.strip().lower() in allowed


def _auth_email_fingerprint(email: str) -> str:
    return hashlib.sha256(email.lower().encode("utf-8")).hexdigest()[:16]


def _check_event_size(payload: EventIn) -> None:
    try:
        validate_no_known_pii(payload.properties)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    size = len(payload.model_dump_json().encode("utf-8"))
    if size > settings.event_payload_limit_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"event payload exceeds {settings.event_payload_limit_bytes} bytes",
        )


def _check_match_profiles(payload: MatchIn | MatchTrainIn) -> None:
    profiles: list[dict[str, Any]] = []
    if isinstance(payload, MatchIn):
        profiles = [payload.profile, *(candidate.profile for candidate in payload.candidates)]
    else:
        profiles = [profile for example in payload.examples for profile in (example.profile, example.candidate)]
    try:
        for profile in profiles:
            validate_no_known_pii(profile)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if len(payload.model_dump_json().encode("utf-8")) > 5_000_000:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="match payload exceeds 5 MB",
        )


def _plan_limits(workspace_id: str) -> dict[str, int]:
    plan = repository.workspace_plan(workspace_id)
    return PLAN_LIMITS.get(plan, PLAN_LIMITS["developer"])


def _billing_cycle_usage(workspace_id: str) -> dict[str, int]:
    """Return metered usage for the active billing cycle, never lifetime usage."""
    now = datetime.now(UTC)
    subscription = repository.subscription(workspace_id)
    period_start = subscription.current_period_start
    period_end = subscription.current_period_end
    if period_start.tzinfo is None:
        period_start = period_start.replace(tzinfo=UTC)
    if period_end.tzinfo is None:
        period_end = period_end.replace(tzinfo=UTC)
    if not (period_start <= now < period_end):
        period_start = datetime(now.year, now.month, 1, tzinfo=UTC)
        next_year = now.year + (1 if now.month == 12 else 0)
        next_month = 1 if now.month == 12 else now.month + 1
        period_end = datetime(next_year, next_month, 1, tzinfo=UTC)
    return repository.usage(workspace_id, period_start=period_start, period_end=period_end)


@lru_cache(maxsize=1)
def _stripe_client() -> StripeClient | None:
    if not settings.stripe_billing_enabled:
        return None
    secret = settings.stripe_secret_key
    if not secret and settings.stripe_secret_arn:
        secret = resolve_secret_string(settings.stripe_secret_arn, settings.aws_region)
    return StripeClient(secret) if secret else None


@lru_cache(maxsize=1)
def _stripe_webhook_secret() -> str | None:
    if not settings.stripe_billing_enabled:
        return None
    if settings.stripe_webhook_secret:
        return settings.stripe_webhook_secret
    if settings.stripe_webhook_secret_arn:
        return resolve_secret_string(settings.stripe_webhook_secret_arn, settings.aws_region)
    return None


def _stripe_price_ids() -> dict[str, str]:
    try:
        values = json.loads(settings.stripe_price_ids_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe price configuration is invalid") from exc
    if not isinstance(values, dict):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe price configuration is invalid")
    return {str(plan): str(price_id) for plan, price_id in values.items() if price_id}


def _stripe_billing_ready() -> bool:
    try:
        prices = _stripe_price_ids()
        return (
            _stripe_client() is not None
            and bool(_stripe_webhook_secret())
            and all(prices.get(plan) for plan in ("starter", "growth", "scale"))
        )
    except Exception:
        logger.exception("Stripe readiness check failed")
        return False


def _stripe_workspace_id(data: dict[str, Any], customer_id: str | None) -> str | None:
    metadata = data.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    for candidate in (metadata.get("workspace_id"), data.get("client_reference_id")):
        if candidate is not None and str(candidate).strip():
            return str(candidate)
    return repository.workspace_for_billing_customer(customer_id) if customer_id else None


def _stripe_subscription_status(value: Any) -> str:
    return {
        "active": "active",
        "trialing": "trialing",
        "past_due": "past_due",
        "unpaid": "past_due",
        "incomplete": "past_due",
        "incomplete_expired": "canceled",
        "canceled": "canceled",
        "paused": "past_due",
    }.get(str(value), "past_due")


def _check_quota(workspace_id: str, resource: str, increment: int = 1) -> None:
    if resource == "webhooks":
        current_value = repository.count_webhooks(workspace_id)
    elif resource == "users":
        current_value = repository.count_identified_users(workspace_id)
    elif resource == "integrations":
        current_value = repository.count_integrations(workspace_id)
    elif resource == "models":
        current_value = len(repository.list_model_versions(workspace_id, "churn")) + repository.count_match_models(workspace_id)
    else:
        current_value = _billing_cycle_usage(workspace_id)[resource]
    limit = _plan_limits(workspace_id)[resource]
    if current_value + increment > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"{resource} quota exceeded for workspace plan",
            headers={"Retry-After": "3600"},
        )


def _model_config_or_default(workspace_id: str, model_name: str) -> dict[str, Any]:
    try:
        return repository.get_model_config(workspace_id, model_name)
    except SQLAlchemyError:
        logger.exception(
            "model configuration unavailable; using defaults",
            extra={"workspace_id": workspace_id, "model_name": model_name},
        )
        return {}


def _module_summaries(workspace_id: str) -> list[ModuleSummary]:
    records = {record.module_key: record for record in repository.list_workspace_modules(workspace_id)}
    return [
        ModuleSummary(
            key=definition.key,
            name=definition.name,
            description=definition.description,
            availability=definition.availability,
            enabled=records[definition.key].enabled if definition.key in records else definition.default_enabled,
            prerequisites=list(definition.prerequisites),
            parameters=list(definition.parameters),
        )
        for definition in MODULE_CATALOG
    ]


def _code_connection_summary(record: Any) -> CodeConnectionSummary:
    consent_status = record.consent_status
    if consent_status == "active" and record.consent_expires_at:
        expiry = record.consent_expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC):
            consent_status = "expired"
    return CodeConnectionSummary(
        connection_id=UUID(record.id),
        provider=record.provider,
        repository_url=record.repository_url,
        ref=record.ref,
        include_paths=list(record.include_paths or []),
        consent_status=consent_status,
        consent_expires_at=record.consent_expires_at,
        read_only_confirmed=record.read_only_confirmed,
        token_configured=record.token_configured,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _code_scan_summary(record: Any) -> CodeScanSummary:
    return CodeScanSummary(
        scan_id=UUID(record.id),
        connection_id=UUID(record.connection_id),
        status=record.status,
        ref=record.ref,
        files_scanned=record.files_scanned,
        findings_count=record.findings_count,
        error=record.error,
        started_at=record.started_at,
        completed_at=record.completed_at,
    )


def _code_finding_summary(record: Any) -> CodeFindingSummary:
    return CodeFindingSummary(
        finding_id=UUID(record.id),
        scan_id=UUID(record.scan_id),
        event_name=record.event_name,
        category=record.category,
        file_path=record.file_path,
        line_number=record.line_number,
        language=record.language,
        confidence=record.confidence,
        evidence=record.evidence,
        suggested_modules=list(record.suggested_modules or []),
        approved_module=record.approved_module,
        approved=record.approved,
    )


def _save_event(payload: EventIn, workspace_id: str, idempotency_key: str | None) -> bool:
    _check_event_size(payload)
    existing = repository.event_by_id(workspace_id, payload.event_id)
    if existing:
        # A previous request may have committed the row just before its SQS
        # publish failed. Re-publish unprocessed events on a safe retry.
        if event_queue and repository.event_processed(workspace_id, payload.event_id) is False:
            event_queue.publish(
                {
                    "workspace_id": workspace_id,
                    "event_id": payload.event_id,
                    "user_id": existing.user_id,
                }
            )
        return False
    _check_quota(workspace_id, "events")
    event = StoredEvent(
        workspace_id=workspace_id,
        event_id=payload.event_id,
        user_id=payload.user_id,
        event=payload.event,
        timestamp=payload.timestamp,
        properties=payload.properties,
        idempotency_key=idempotency_key,
    )
    created = repository.insert_event(event)
    if created:
        repository.increment_usage(workspace_id, events=1)
        if event_queue:
            event_queue.publish(
                {
                    "workspace_id": workspace_id,
                    "event_id": payload.event_id,
                    "user_id": payload.user_id,
                }
            )
        else:
            if event_lake:
                event_lake.write(event)
            _materialize_user_features(workspace_id, payload.user_id)
            repository.mark_event_processed(workspace_id, payload.event_id)
    return created


def _materialize_user_features(workspace_id: str, user_id: str) -> None:
    events = repository.user_events(workspace_id, user_id)
    traits = repository.user_traits(workspace_id, user_id)
    features = build_features(events, traits)
    repository.save_features(workspace_id, user_id, features)
    if online_features:
        online_features.put_features(workspace_id, user_id, features)


def _features_for_prediction(workspace_id: str, user_id: str) -> dict[str, float | int]:
    if online_features:
        try:
            online = online_features.get_features(workspace_id, user_id)
        except Exception:
            logger.warning("online feature lookup failed; using relational fallback", exc_info=True)
            online = None
        if online:
            return online
    events = repository.user_events(workspace_id, user_id)
    traits = repository.user_traits(workspace_id, user_id)
    return build_features(events, traits)


def _risk(score: float) -> str:
    return "high" if score >= 0.70 else "medium" if score >= 0.40 else "low"


def _score_conversion(
    features: dict[str, float | int], workspace_id: str
) -> tuple[float, str, list[PredictionReason], str]:
    result = score_conversion(features)
    reasons = [PredictionReason(**reason) for reason in result["reasons"]]
    return result["score"], result["model_version"], reasons, _engine_state(workspace_id)


def _enqueue_prediction_webhook(
    workspace_id: str,
    *,
    event_type: str,
    score: float,
    payload_data: dict[str, object],
) -> None:
    for endpoint in repository.list_webhooks(workspace_id):
        if not endpoint.enabled or event_type not in endpoint.event_types or score < endpoint.threshold:
            continue
        resource_id = payload_data.get("prediction_id", payload_data.get("signal_id", str(uuid4())))
        payload = {
            "id": str(resource_id),
            "type": event_type,
            "created_at": str(payload_data.get("generated_at", "")),
            "data": payload_data,
        }
        delivery_id = repository.create_webhook_delivery(
            workspace_id,
            endpoint.id,
            event_type,
            payload,
        )
        if webhook_queue:
            webhook_queue.publish({"delivery_id": delivery_id})
        else:
            logger.info("webhook delivery queued locally without worker", extra={"delivery_id": delivery_id})


def _enqueue_webhook_events(workspace_id: str, prediction: ChurnPrediction) -> None:
    if prediction.risk != "high":
        return
    event_type = "churn.high"
    _enqueue_prediction_webhook(
        workspace_id,
        event_type=event_type,
        score=prediction.score,
        payload_data=prediction.model_dump(mode="json"),
    )


def _engine_state(workspace_id: str) -> str:
    # Production model promotion is implemented by the training worker. Until then,
    # this state is explicit so the dashboard can present the cold-start journey.
    config = _model_config_or_default(workspace_id, "churn")
    if config.get("production_model_version") or _sagemaker_for_workspace(workspace_id):
        return "production"
    usage = repository.usage(workspace_id)
    if usage["events"] < 1_000:
        return "cold_start"
    return "baseline"


def _sagemaker_for_workspace(workspace_id: str) -> SageMakerChurnScorer | None:
    deployment = repository.deployment(workspace_id)
    endpoint_name = deployment.endpoint_name or settings.sagemaker_endpoint_name
    if not endpoint_name:
        return None
    if sagemaker_churn and endpoint_name == sagemaker_churn.endpoint_name:
        return sagemaker_churn
    return SageMakerChurnScorer(endpoint_name, deployment.region)


def _score_churn(features: dict[str, float | int], workspace_id: str) -> tuple[float, str, list[PredictionReason], str]:
    workspace_sagemaker = _sagemaker_for_workspace(workspace_id)
    if workspace_sagemaker:
        try:
            result = workspace_sagemaker.score(features)
            reasons = [PredictionReason(**reason) for reason in result.reasons]
            return result.score, result.model_version, reasons, "production"
        except SageMakerInferenceError:
            logger.warning(
                "SageMaker churn endpoint unavailable; using baseline",
                extra={"workspace_id": workspace_id, "endpoint": workspace_sagemaker.endpoint_name},
                exc_info=True,
            )
    result = score_baseline(features)
    fallback_state = "baseline" if workspace_sagemaker else _engine_state(workspace_id)
    return (
        result.score,
        "churn_baseline_v0",
        [PredictionReason(**reason) for reason in result.reasons],
        fallback_state,
    )


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(environment=settings.environment)


@app.get("/ready", response_model=ReadinessResponse)
def readiness() -> ReadinessResponse:
    """Report whether the API can reach its configured control-plane database."""

    checks = {
        "database": "ok",
        "event_processing": "sqs" if event_queue else "inline",
        "inference": "sagemaker" if sagemaker_churn else "baseline",
    }
    try:
        with database.Session() as session:
            session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("readiness database check failed")
        checks["database"] = "error"
    required_ready = checks["database"] == "ok"
    if settings.environment == "production":
        if settings.stripe_billing_enabled:
            checks["billing"] = "stripe" if _stripe_billing_ready() else "error"
            required_ready = required_ready and checks["billing"] == "stripe"
        else:
            checks["billing"] = "disabled"
    return ReadinessResponse(
        status="ready" if required_ready else "not_ready",
        environment=settings.environment,
        checks=checks,
    )


@app.get("/v1/auth/config", response_model=AuthConfigResponse)
def auth_config() -> AuthConfigResponse:
    return AuthConfigResponse(signup_mode="open" if _auth_signup_mode() == "open" else "waitlist")


@app.post("/v1/auth/waitlist", response_model=AuthWaitlistResponse, status_code=status.HTTP_202_ACCEPTED)
def request_waitlist(payload: AuthEmailIn) -> AuthWaitlistResponse:
    """Record waitlist interest without persisting the visitor's email address."""

    email = payload.email.strip().lower()
    email_fingerprint = _auth_email_fingerprint(email)
    control_repository.write_audit(
        "auth.waitlist_requested",
        "auth",
        resource_id=email_fingerprint,
        metadata={"email_fingerprint": email_fingerprint},
    )
    if email_client:
        try:
            email_client.send_waitlist_confirmation(email)
        except EmailDeliveryError as exc:
            logger.exception(
                "waitlist confirmation email failed",
                extra={"error_code": exc.args[0] if exc.args else "SESError"},
            )
            control_repository.write_audit(
                "auth.waitlist_email_failed",
                "auth",
                resource_id=email_fingerprint,
                metadata={"email_fingerprint": email_fingerprint},
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Não foi possível enviar o e-mail de confirmação. Tente novamente.",
            ) from exc
    return AuthWaitlistResponse()


@app.post("/v1/auth/signup", response_model=AuthSignupResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: AuthSignupIn) -> AuthSignupResponse:
    email = payload.email.strip().lower()
    if not _auth_signup_allowed(email):
        control_repository.write_audit(
            "auth.signup_waitlisted",
            "auth",
            metadata={"email_fingerprint": _auth_email_fingerprint(email)},
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="O cadastro está em fila de espera. O acesso inicial é liberado por convite.",
        )
    try:
        result = _cognito_or_503().sign_up(email, payload.password)
    except CognitoAuthError as exc:
        _raise_auth_error(exc)
    return AuthSignupResponse(**result)


@app.post("/v1/auth/confirm", response_model=AuthMessage)
def confirm_signup(payload: AuthConfirmIn) -> AuthMessage:
    try:
        _cognito_or_503().confirm_sign_up(payload.email.strip().lower(), payload.code)
    except CognitoAuthError as exc:
        _raise_auth_error(exc)
    return AuthMessage(status="confirmed")


@app.post("/v1/auth/login", response_model=AuthTokens)
def login(payload: AuthLoginIn) -> AuthTokens:
    try:
        result = _cognito_or_503().login(payload.email.strip().lower(), payload.password)
    except CognitoAuthError as exc:
        _raise_auth_error(exc)
    return AuthTokens(**result)


@app.post("/v1/auth/refresh", response_model=AuthTokens)
def refresh(payload: AuthRefreshIn) -> AuthTokens:
    try:
        result = _cognito_or_503().refresh(payload.refresh_token)
    except CognitoAuthError as exc:
        _raise_auth_error(exc)
    return AuthTokens(**result)


@app.post("/v1/auth/forgot-password", response_model=AuthMessage)
def forgot_password(payload: AuthEmailIn) -> AuthMessage:
    try:
        result = _cognito_or_503().forgot_password(payload.email.strip().lower())
    except CognitoAuthError as exc:
        _raise_auth_error(exc)
    return AuthMessage(status="sent", code_delivery=result.get("code_delivery"))


@app.post("/v1/auth/confirm-forgot-password", response_model=AuthMessage)
def confirm_forgot_password(payload: AuthForgotConfirmIn) -> AuthMessage:
    try:
        _cognito_or_503().confirm_forgot_password(
            payload.email.strip().lower(), payload.code, payload.password
        )
    except CognitoAuthError as exc:
        _raise_auth_error(exc)
    return AuthMessage(status="confirmed")


@app.post("/v1/workspaces", response_model=WorkspaceSummary, status_code=status.HTTP_201_CREATED)
def create_workspace(
    payload: WorkspaceCreateIn,
    user_id: str = Depends(admin_user_id),
) -> WorkspaceSummary:
    workspace_id = control_repository.create_workspace(payload.name, user_id)
    control_repository.write_audit(
        "workspace.created",
        "workspace",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=workspace_id,
        metadata={"name": payload.name},
    )
    return WorkspaceSummary(workspace_id=workspace_id, name=payload.name, role="owner")


@app.get("/v1/me", response_model=MeResponse)
def me(user_id: str = Depends(admin_user_id)) -> MeResponse:
    return MeResponse(
        user_id=user_id,
        workspaces=[
            WorkspaceSummary(workspace_id=workspace.id, name=workspace.name, role=role)
            for workspace, role in control_repository.list_workspaces_with_roles(user_id)
        ],
    )


@app.post(
    "/v1/onboarding/bootstrap",
    response_model=OnboardingBootstrapResponse,
    status_code=status.HTTP_201_CREATED,
)
def onboarding_bootstrap(
    payload: WorkspaceCreateIn,
    user_id: str = Depends(admin_user_id),
) -> OnboardingBootstrapResponse:
    workspace_id = control_repository.create_workspace(payload.name, user_id)
    try:
        raw_key, prefix = control_repository.create_api_key(workspace_id, user_id, "default")
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    control_repository.write_audit(
        "workspace.created",
        "workspace",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=workspace_id,
        metadata={"name": payload.name, "source": "onboarding"},
    )
    control_repository.write_audit(
        "api_key.created",
        "api_key",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        metadata={"name": "default", "prefix": prefix},
    )
    workspace = WorkspaceSummary(workspace_id=workspace_id, name=payload.name, role="owner")
    api_key = APIKeyCreated(
        workspace_id=workspace_id,
        name="default",
        key=raw_key,
        prefix=prefix,
    )
    return OnboardingBootstrapResponse(workspace=workspace, api_key=api_key)


@app.get("/v1/workspaces", response_model=list[WorkspaceSummary])
def list_workspaces(user_id: str = Depends(admin_user_id)) -> list[WorkspaceSummary]:
    return [
        WorkspaceSummary(workspace_id=workspace.id, name=workspace.name, role=role)
        for workspace, role in control_repository.list_workspaces_with_roles(user_id)
    ]


@app.get("/v1/workspaces/{workspace_id}/export")
def export_workspace(
    workspace_id: str,
    user_id: str = Depends(admin_user_id),
) -> dict[str, Any]:
    _require_workspace_admin(workspace_id, user_id)
    control_repository.write_audit(
        "workspace.exported",
        "workspace",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=workspace_id,
    )
    return repository.export_workspace(workspace_id)


@app.delete("/v1/workspaces/{workspace_id}")
def delete_workspace(
    workspace_id: str,
    user_id: str = Depends(admin_user_id),
) -> dict[str, str]:
    if control_repository.workspace_role(workspace_id, user_id) != "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="workspace owner role required")
    subscription = repository.subscription(workspace_id)
    if subscription.provider == "stripe" and subscription.status != "canceled":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cancel the Stripe subscription through the billing portal before deleting the workspace",
        )
    deleted_event_objects = event_lake.delete_workspace(workspace_id) if event_lake else 0
    deleted_feature_snapshots = online_features.delete_workspace(workspace_id) if online_features else 0
    repository.delete_workspace(workspace_id)
    control_repository.write_audit(
        "workspace.deleted",
        "workspace",
        actor_user_id=user_id,
        resource_id=workspace_id,
    )
    return {
        "workspace_id": workspace_id,
        "status": "deleted",
        "event_objects_deleted": str(deleted_event_objects),
        "feature_snapshots_deleted": str(deleted_feature_snapshots),
    }


@app.post(
    "/v1/workspaces/{workspace_id}/api-keys",
    response_model=APIKeyCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_api_key(
    workspace_id: str,
    payload: APIKeyCreateIn,
    user_id: str = Depends(admin_user_id),
) -> APIKeyCreated:
    try:
        raw_key, prefix = control_repository.create_api_key(workspace_id, user_id, payload.name)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    control_repository.write_audit(
        "api_key.created",
        "api_key",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        metadata={"name": payload.name, "prefix": prefix},
    )
    return APIKeyCreated(
        workspace_id=workspace_id,
        name=payload.name,
        key=raw_key,
        prefix=prefix,
    )


@app.get("/v1/workspaces/{workspace_id}/api-keys", response_model=list[APIKeySummary])
def list_api_keys(
    workspace_id: str,
    user_id: str = Depends(admin_user_id),
) -> list[APIKeySummary]:
    _require_workspace_admin(workspace_id, user_id)
    return [
        APIKeySummary(
            key_id=UUID(record.id),
            name=record.name,
            prefix=record.prefix,
            revoked=record.revoked,
            created_at=record.created_at,
            last_used_at=record.last_used_at,
        )
        for record in control_repository.list_api_keys(workspace_id)
    ]


@app.delete("/v1/workspaces/{workspace_id}/api-keys/{key_id}")
def revoke_api_key(
    workspace_id: str,
    key_id: UUID,
    user_id: str = Depends(admin_user_id),
) -> dict[str, str]:
    _require_workspace_admin(workspace_id, user_id)
    if not control_repository.revoke_api_key(workspace_id, str(key_id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="api key not found")
    control_repository.write_audit(
        "api_key.revoked",
        "api_key",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=str(key_id),
    )
    return {"key_id": str(key_id), "status": "revoked"}


@app.post(
    "/v1/workspaces/{workspace_id}/api-keys/{key_id}/rotate",
    response_model=APIKeyCreated,
    status_code=status.HTTP_201_CREATED,
)
def rotate_api_key(
    workspace_id: str,
    key_id: UUID,
    payload: APIKeyCreateIn,
    user_id: str = Depends(admin_user_id),
) -> APIKeyCreated:
    _require_workspace_admin(workspace_id, user_id)
    if not control_repository.revoke_api_key(workspace_id, str(key_id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="api key not found")
    try:
        raw_key, prefix = control_repository.create_api_key(workspace_id, user_id, payload.name)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    control_repository.write_audit(
        "api_key.rotated",
        "api_key",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=str(key_id),
        metadata={"name": payload.name, "prefix": prefix},
    )
    return APIKeyCreated(workspace_id=workspace_id, name=payload.name, key=raw_key, prefix=prefix)


@app.post("/v1/events", response_model=EventAccepted, status_code=status.HTTP_202_ACCEPTED)
def ingest_event(
    payload: EventIn,
    workspace_id: str = Depends(workspace_from_api_key),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> EventAccepted:
    created = _save_event(payload, workspace_id, idempotency_key)
    return EventAccepted(event_id=payload.event_id, status="accepted" if created else "duplicate")


@app.post("/v1/events/batch", response_model=EventBatchAccepted, status_code=status.HTTP_202_ACCEPTED)
def ingest_event_batch(
    payload: EventBatchIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> EventBatchAccepted:
    if len(payload.events) > settings.max_batch_events:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"batch exceeds {settings.max_batch_events} events",
        )
    items: list[EventBatchItem] = []
    for event in payload.events:
        try:
            created = _save_event(event, workspace_id, event.event_id)
            items.append(
                EventBatchItem(
                    event_id=event.event_id,
                    status="accepted" if created else "duplicate",
                )
            )
        except HTTPException as exc:
            item_status = "quota_exceeded" if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS else "invalid"
            items.append(EventBatchItem(event_id=event.event_id, status=item_status, detail=str(exc.detail)))
    return EventBatchAccepted(items=items)


@app.post("/v1/identify", response_model=IdentifyAccepted, status_code=status.HTTP_202_ACCEPTED)
def identify(payload: IdentifyIn, workspace_id: str = Depends(workspace_from_api_key)) -> IdentifyAccepted:
    try:
        validate_no_known_pii(payload.traits)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if not repository.identity_exists(workspace_id, payload.user_id):
        _check_quota(workspace_id, "users")
    repository.add_identify(workspace_id, payload.user_id, payload.traits)
    _materialize_user_features(workspace_id, payload.user_id)
    return IdentifyAccepted(user_id=payload.user_id)


@app.post("/v1/outcomes", response_model=OutcomeAccepted, status_code=status.HTTP_202_ACCEPTED)
def record_outcome(payload: OutcomeIn, workspace_id: str = Depends(workspace_from_api_key)) -> OutcomeAccepted:
    try:
        validate_no_known_pii(payload.value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    try:
        outcome_id = repository.add_outcome(
            StoredOutcome(
                workspace_id=workspace_id,
                user_id=payload.user_id,
                outcome=payload.outcome,
                timestamp=payload.timestamp,
                prediction_id=payload.prediction_id,
                value=payload.value,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return OutcomeAccepted(outcome_id=UUID(outcome_id))


@app.get("/v1/predict/churn/{user_id}", response_model=ChurnPrediction)
def predict_churn(user_id: str, workspace_id: str = Depends(workspace_from_api_key)) -> ChurnPrediction:
    _check_quota(workspace_id, "predictions")
    features = _features_for_prediction(workspace_id, user_id)
    score, model_version, reasons, engine_state = _score_churn(features, workspace_id)
    prediction_id = uuid4()
    response = ChurnPrediction(
        prediction_id=prediction_id,
        workspace_id=workspace_id,
        user_id=user_id,
        score=score,
        risk=_risk(score),
        engine_state=engine_state,
        model_version=model_version,
        reasons=reasons,
    )
    repository.save_prediction(
        {
            "id": str(prediction_id),
            "workspace_id": workspace_id,
            "user_id": user_id,
            "model_name": "churn",
            "model_version": model_version,
            "engine_state": engine_state,
            "score": response.score,
            "risk": response.risk,
            "reasons": [reason.model_dump() for reason in reasons],
            "generated_at": response.generated_at,
        }
    )
    repository.increment_usage(workspace_id, predictions=1)
    _enqueue_webhook_events(workspace_id, response)
    return response


@app.get("/v1/predict/conversion/{user_id}", response_model=ConversionPrediction)
def predict_conversion(user_id: str, workspace_id: str = Depends(workspace_from_api_key)) -> ConversionPrediction:
    _check_quota(workspace_id, "predictions")
    features = _features_for_prediction(workspace_id, user_id)
    score, model_version, reasons, engine_state = _score_conversion(features, workspace_id)
    intent = _risk(score)
    config = _model_config_or_default(workspace_id, "conversion")
    action = config.get("action_by_intent", {}).get(intent)
    prediction_id = uuid4()
    response = ConversionPrediction(
        prediction_id=prediction_id,
        workspace_id=workspace_id,
        user_id=user_id,
        score=score,
        intent=intent,
        engine_state=engine_state,
        model_version=model_version,
        reasons=reasons,
        action=action,
    )
    repository.save_prediction(
        {
            "id": str(prediction_id),
            "workspace_id": workspace_id,
            "user_id": user_id,
            "model_name": "conversion",
            "model_version": model_version,
            "engine_state": engine_state,
            "score": response.score,
            "risk": response.intent,
            "reasons": [reason.model_dump() for reason in reasons],
            "generated_at": response.generated_at,
        }
    )
    repository.increment_usage(workspace_id, predictions=1)
    if intent == "high":
        _enqueue_prediction_webhook(
            workspace_id,
            event_type="conversion.high",
            score=response.score,
            payload_data=response.model_dump(mode="json"),
        )
    return response


@app.get("/v1/predict/ltv/{user_id}", response_model=LTVPrediction)
def predict_ltv(user_id: str, workspace_id: str = Depends(workspace_from_api_key)) -> LTVPrediction:
    _check_quota(workspace_id, "predictions")
    features = _features_for_prediction(workspace_id, user_id)
    traits = repository.user_traits(workspace_id, user_id)
    config = _model_config_or_default(workspace_id, "ltv")
    horizon_days = int(config.get("horizon_days", 365))
    currency = str(config.get("currency", "BRL"))
    result = score_ltv(features, traits, horizon_days=horizon_days)
    prediction_id = uuid4()
    response = LTVPrediction(
        prediction_id=prediction_id,
        workspace_id=workspace_id,
        user_id=user_id,
        predicted_ltv=result["predicted_ltv"],
        currency=currency,
        horizon_days=result["horizon_days"],
        confidence=result["confidence"],
        engine_state=_engine_state(workspace_id),
        model_version=result["model_version"],
        reasons=[PredictionReason(**reason) for reason in result["reasons"]],
    )
    repository.save_signal(
        workspace_id,
        "ltv",
        user_id=user_id,
        score=response.predicted_ltv,
        payload=response.model_dump(mode="json"),
        signal_id=str(prediction_id),
    )
    repository.increment_usage(workspace_id, predictions=1)
    return response


@app.get("/v1/next-best-action/{user_id}", response_model=NextBestAction)
def next_best_action(user_id: str, workspace_id: str = Depends(workspace_from_api_key)) -> NextBestAction:
    _check_quota(workspace_id, "predictions")
    features = _features_for_prediction(workspace_id, user_id)
    churn_score, _, _, engine_state = _score_churn(features, workspace_id)
    conversion_score, _, _, _ = _score_conversion(features, workspace_id)
    action_config = _model_config_or_default(workspace_id, "actions").get("actions", {})
    result = recommend_action(
        features,
        churn_score=churn_score,
        conversion_score=conversion_score,
        actions=action_config,
    )
    signal_id = uuid4()
    response = NextBestAction(
        signal_id=signal_id,
        workspace_id=workspace_id,
        user_id=user_id,
        action=result["action"],
        priority=result["priority"],
        confidence=result["confidence"],
        engine_state=engine_state,
        model_version="next_best_action_rules_v0",
        triggered_by=result["triggered_by"],
        rationale=result["rationale"],
    )
    repository.save_signal(
        workspace_id,
        "next_best_action",
        user_id=user_id,
        score=response.confidence,
        payload=response.model_dump(mode="json"),
        signal_id=str(signal_id),
    )
    repository.increment_usage(workspace_id, predictions=1)
    if response.priority == "high":
        _enqueue_prediction_webhook(
            workspace_id,
            event_type="action.high",
            score=response.confidence,
            payload_data=response.model_dump(mode="json"),
        )
    return response


@app.get("/v1/anomalies/{user_id}", response_model=AnomalyResponse)
def user_anomalies(user_id: str, workspace_id: str = Depends(workspace_from_api_key)) -> AnomalyResponse:
    features = _features_for_prediction(workspace_id, user_id)
    snapshots = repository.feature_snapshots(workspace_id)
    cohort = [record.features or {} for record in snapshots if record.user_id != user_id]
    config = AnomalyConfig(**_model_config_or_default(workspace_id, "anomalies"))
    if len(cohort) < config.minimum_cohort_size:
        anomalies = []
    else:
        selected_features = set(config.enabled_features)
        if selected_features:
            features = {key: value for key, value in features.items() if key in selected_features}
            cohort = [{key: value for key, value in item.items() if key in selected_features} for item in cohort]
        anomalies = detect_anomalies(features, cohort, threshold=config.z_score_threshold)
    signal_id = uuid4()
    response = AnomalyResponse(
        signal_id=signal_id,
        workspace_id=workspace_id,
        user_id=user_id,
        status="anomalous" if anomalies else "normal",
        anomalies=[Anomaly(**item) for item in anomalies],
        model_version="anomaly_cohort_zscore_v0",
    )
    repository.save_signal(
        workspace_id,
        "anomaly",
        user_id=user_id,
        score=max((item.z_score for item in anomalies), default=0.0),
        payload=response.model_dump(mode="json"),
        signal_id=str(signal_id),
    )
    if anomalies:
        _enqueue_prediction_webhook(
            workspace_id,
            event_type="anomaly.detected",
            score=min(1.0, max(item.z_score for item in anomalies) / 6.0),
            payload_data=response.model_dump(mode="json"),
        )
    return response


@app.get("/v1/models", response_model=list[ModelSummary])
def list_models(workspace_id: str = Depends(workspace_from_api_key)) -> list[ModelSummary]:
    configured_modules = {
        record.module_key: record.enabled
        for record in repository.list_workspace_modules(workspace_id)
    }

    def enabled(module_key: str) -> bool:
        definition = get_module_definition(module_key)
        return configured_modules.get(module_key, definition.default_enabled if definition else False)

    models: list[ModelSummary] = []
    if enabled("churn"):
        config = _model_config_or_default(workspace_id, "churn")
        version = config.get(
            "production_model_version",
            settings.sagemaker_model_version or "churn_baseline_v0",
        )
        state = "production" if config.get("production_model_version") or sagemaker_churn else "baseline"
        models.append(ModelSummary(name="churn", version=version, status=state))

    for module_key, version in MODEL_RUNTIME_VERSIONS.items():
        if enabled(module_key):
            models.append(ModelSummary(name=module_key, version=version, status="baseline"))
    return models


@app.get("/v1/models/churn/versions", response_model=list[ModelVersionSummary])
def list_churn_model_versions(
    workspace_id: str = Depends(workspace_from_api_key),
) -> list[ModelVersionSummary]:
    return [
        ModelVersionSummary(
            model_name=record.model_name,
            version=record.version,
            status=record.status,
            artifact_uri=record.artifact_uri,
            dataset_version=record.dataset_version,
            feature_version=record.feature_version,
            metrics=record.metrics or {},
            trained_at=record.created_at,
            promoted_at=record.promoted_at,
        )
        for record in repository.list_model_versions(workspace_id, "churn")
    ]


def _require_workspace_admin(workspace_id: str, user_id: str) -> None:
    if control_repository.workspace_role(workspace_id, user_id) not in {"owner", "admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="workspace admin role required")


@app.post(
    "/v1/workspaces/{workspace_id}/models/churn/versions",
    response_model=ModelVersionSummary,
    status_code=status.HTTP_201_CREATED,
)
def register_churn_model_version(
    workspace_id: str,
    payload: ModelVersionRegisterIn,
    user_id: str = Depends(admin_user_id),
) -> ModelVersionSummary:
    _require_workspace_admin(workspace_id, user_id)
    repository.register_model_version(
        workspace_id,
        "churn",
        payload.version,
        payload.artifact_uri,
        payload.dataset_version,
        payload.feature_version,
        payload.metrics,
    )
    control_repository.write_audit(
        "model_version.registered",
        "model_version",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=payload.version,
        metadata={"model_name": "churn", "metrics": payload.metrics},
    )
    record = next(
        record
        for record in repository.list_model_versions(workspace_id, "churn")
        if record.version == payload.version
    )
    return ModelVersionSummary(
        model_name=record.model_name,
        version=record.version,
        status=record.status,
        artifact_uri=record.artifact_uri,
        dataset_version=record.dataset_version,
        feature_version=record.feature_version,
        metrics=record.metrics or {},
        trained_at=record.created_at,
        promoted_at=record.promoted_at,
    )


@app.post(
    "/v1/workspaces/{workspace_id}/models/churn/versions/{version}/promote",
    response_model=ModelVersionSummary,
)
def promote_churn_model_version(
    workspace_id: str,
    version: str,
    user_id: str = Depends(admin_user_id),
) -> ModelVersionSummary:
    _require_workspace_admin(workspace_id, user_id)
    try:
        repository.promote_model_version(workspace_id, "churn", version)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    control_repository.write_audit(
        "model_version.promoted",
        "model_version",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=version,
        metadata={"model_name": "churn"},
    )
    record = next(
        record
        for record in repository.list_model_versions(workspace_id, "churn")
        if record.version == version
    )
    return ModelVersionSummary(
        model_name=record.model_name,
        version=record.version,
        status=record.status,
        artifact_uri=record.artifact_uri,
        dataset_version=record.dataset_version,
        feature_version=record.feature_version,
        metrics=record.metrics or {},
        trained_at=record.created_at,
        promoted_at=record.promoted_at,
    )


@app.get("/v1/dashboard/summary", response_model=DashboardSummary)
def dashboard_summary(workspace_id: str = Depends(workspace_from_api_key)) -> DashboardSummary:
    counts = repository.prediction_counts(workspace_id)
    return DashboardSummary(
        users_analyzed=repository.users_with_predictions(workspace_id),
        predictions=counts["total"],
        high_risk=counts["high"],
        medium_risk=counts["medium"],
        low_risk=counts["low"],
        engine_state=_engine_state(workspace_id),
    )


@app.get("/v1/dashboard/churn-drivers", response_model=ChurnRiskDrivers)
def dashboard_churn_drivers(
    workspace_id: str = Depends(workspace_from_api_key),
) -> ChurnRiskDrivers:
    return ChurnRiskDrivers(**repository.churn_risk_drivers(workspace_id))


@app.get("/v1/dashboard/impact", response_model=ImpactSummary)
def dashboard_impact(workspace_id: str = Depends(workspace_from_api_key)) -> ImpactSummary:
    try:
        return ImpactSummary(**repository.impact_summary(workspace_id))
    except SQLAlchemyError:
        logger.exception(
            "impact data unavailable; returning an empty dashboard state",
            extra={"workspace_id": workspace_id},
        )
        return ImpactSummary(
            predictions=0,
            labeled_predictions=0,
            outcomes=0,
            top_10_labeled=0,
            top_10_positive_rate=0.0,
            rest_positive_rate=0.0,
            lift=0.0,
            mrr_attributed=0.0,
        )


@app.get("/v1/dashboard/drift", response_model=DriftSummary)
def dashboard_drift(workspace_id: str = Depends(workspace_from_api_key)) -> DriftSummary:
    reference, current = repository.feature_drift_samples(workspace_id)
    return DriftSummary(**feature_drift_report(reference, current))


@app.post("/v1/rank", response_model=RankResponse)
def rank(
    payload: RankIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> RankResponse:
    _check_quota(workspace_id, "predictions")
    ranked = rank_candidates(
        payload.context,
        payload.candidates,
        payload.limit,
        exploration_epsilon=payload.exploration_epsilon,
        seed=payload.request_id,
    )
    response = RankResponse(
        request_id=payload.request_id,
        model_version="ranking_baseline_v0",
        results=[
            {
                **item,
                "reasons": [PredictionReason(**reason) for reason in item["reasons"]],
            }
            for item in ranked
        ],
    )
    repository.save_ranking_request(
        workspace_id,
        response.request_id,
        [
            {"candidate_id": item.candidate_id, "rank": item.rank, "score": item.score}
            for item in response.results
        ],
    )
    repository.increment_usage(workspace_id, predictions=1)
    return response


def _match_model_from_record(record: Any) -> MatchModel:
    return MatchModel(
        model_name=record.model_name,
        version=record.version,
        algorithm=record.algorithm,
        feature_names=tuple(record.feature_names or []),
        coefficients=tuple(float(value) for value in (record.coefficients or [])),
        intercept=float(record.intercept or 0.0),
        metrics=dict(record.metrics or {}),
        training_examples=int(record.training_examples or 0),
        trained_at=record.trained_at,
    )


@app.post("/v1/match/train", response_model=MatchTrainResponse, status_code=status.HTTP_201_CREATED)
def train_match(
    payload: MatchTrainIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> MatchTrainResponse:
    _check_match_profiles(payload)
    if repository.get_match_model(workspace_id, payload.model_name) is None:
        _check_quota(workspace_id, "models")
    try:
        model = fit_match_model(
            [example.model_dump() for example in payload.examples],
            payload.model_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    repository.save_match_model(
        workspace_id,
        payload.model_name,
        version=model.version,
        algorithm=model.algorithm,
        feature_names=list(model.feature_names),
        coefficients=list(model.coefficients),
        intercept=model.intercept,
        metrics=model.metrics,
        training_examples=model.training_examples,
        trained_at=model.trained_at,
    )
    return MatchTrainResponse(
        model_name=model.model_name,
        model_version=model.version,
        algorithm=model.algorithm,
        training_examples=model.training_examples,
        metrics=model.metrics,
        trained_at=model.trained_at,
    )


@app.post("/v1/match", response_model=MatchResponse)
def match(
    payload: MatchIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> MatchResponse:
    _check_match_profiles(payload)
    _check_quota(workspace_id, "predictions")
    record = repository.get_match_model(workspace_id, payload.model_name)
    model = _match_model_from_record(record) if record else None
    scored: list[dict[str, Any]] = []
    for candidate in payload.candidates:
        score, reasons = score_pair(model, payload.profile, candidate.profile)
        scored.append(
            {
                "candidate_id": candidate.candidate_id,
                "score": score,
                "reasons": reasons,
            }
        )
    scored.sort(key=lambda item: (-item["score"], item["candidate_id"]))
    selected = scored[: payload.limit]
    for index, item in enumerate(selected, start=1):
        item["rank"] = index
    response = MatchResponse(
        request_id=payload.request_id,
        model_name=payload.model_name,
        model_version=model.version if model else "match_baseline_v0",
        mode="trained" if model else "baseline",
        results=[
            MatchedCandidate(
                candidate_id=item["candidate_id"],
                rank=item["rank"],
                score=item["score"],
                reasons=[PredictionReason(**reason) for reason in item["reasons"]],
            )
            for item in selected
        ],
    )
    repository.save_match_request(
        workspace_id,
        response.request_id,
        response.model_name,
        payload.profile,
        [candidate.model_dump() for candidate in payload.candidates],
        [item.model_dump() for item in response.results],
    )
    repository.increment_usage(workspace_id, predictions=1)
    return response


@app.post("/v1/match/feedback", response_model=MatchFeedbackAccepted, status_code=status.HTTP_202_ACCEPTED)
def match_feedback(
    payload: MatchFeedbackIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> MatchFeedbackAccepted:
    try:
        feedback_id = repository.add_match_feedback(
            workspace_id,
            payload.request_id,
            payload.candidate_id,
            payload.outcome,
            payload.value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return MatchFeedbackAccepted(feedback_id=UUID(feedback_id))


@app.get("/v1/match/models", response_model=list[MatchModelSummary])
def list_match_models(workspace_id: str = Depends(workspace_from_api_key)) -> list[MatchModelSummary]:
    return [
        MatchModelSummary(
            model_name=record.model_name,
            model_version=record.version,
            algorithm=record.algorithm,
            training_examples=record.training_examples,
            metrics=record.metrics or {},
            trained_at=record.trained_at,
        )
        for record in repository.list_match_models(workspace_id)
    ]


@app.post("/v1/rank/feedback", response_model=RankFeedbackAccepted, status_code=status.HTTP_202_ACCEPTED)
def rank_feedback(
    payload: RankFeedbackIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> RankFeedbackAccepted:
    try:
        feedback_id = repository.add_ranking_feedback(
            workspace_id,
            payload.request_id,
            payload.candidate_id,
            payload.outcome,
            payload.value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return RankFeedbackAccepted(feedback_id=UUID(feedback_id))


@app.get("/v1/rank/metrics", response_model=RankingMetrics)
def ranking_metrics(workspace_id: str = Depends(workspace_from_api_key)) -> RankingMetrics:
    return RankingMetrics(**repository.ranking_metrics(workspace_id))


@app.get("/v1/dashboard/predictions", response_model=list[PredictionSummary])
def dashboard_predictions(
    workspace_id: str = Depends(workspace_from_api_key),
    limit: int = 100,
) -> list[PredictionSummary]:
    if limit < 1 or limit > 500:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 500")
    return [
        PredictionSummary(
            prediction_id=UUID(record.id),
            user_id=record.user_id,
            score=record.score,
            risk=record.risk,
            model_version=record.model_version,
            generated_at=record.generated_at,
        )
        for record in repository.recent_predictions(workspace_id, limit)
    ]


@app.get("/v1/onboarding/status", response_model=OnboardingStatus)
def onboarding_status(workspace_id: str = Depends(workspace_from_api_key)) -> OnboardingStatus:
    usage_data = repository.usage(workspace_id)
    config = _model_config_or_default(workspace_id, "churn")
    return OnboardingStatus(
        events_received=usage_data["events"],
        predictions_generated=usage_data["predictions"],
        has_churn_config=bool(config),
        engine_state=_engine_state(workspace_id),
    )


@app.get("/v1/models/churn/config", response_model=ChurnConfig)
def get_churn_config(workspace_id: str = Depends(workspace_from_api_key)) -> ChurnConfig:
    config = _model_config_or_default(workspace_id, "churn")
    return ChurnConfig(**config) if config else ChurnConfig()


@app.put("/v1/models/churn/config", response_model=ChurnConfig)
def update_churn_config(
    payload: ChurnConfig,
    workspace_id: str = Depends(workspace_from_api_key),
) -> ChurnConfig:
    repository.save_model_config(workspace_id, "churn", payload.model_dump())
    control_repository.write_audit(
        "model_config.updated",
        "model_config",
        workspace_id=workspace_id,
        resource_id="churn",
        metadata=payload.model_dump(),
    )
    return payload


@app.get("/v1/models/conversion/config", response_model=ConversionConfig)
def get_conversion_config(workspace_id: str = Depends(workspace_from_api_key)) -> ConversionConfig:
    config = _model_config_or_default(workspace_id, "conversion")
    return ConversionConfig(**config) if config else ConversionConfig()


@app.put("/v1/models/conversion/config", response_model=ConversionConfig)
def update_conversion_config(
    payload: ConversionConfig,
    workspace_id: str = Depends(workspace_from_api_key),
) -> ConversionConfig:
    repository.save_model_config(workspace_id, "conversion", payload.model_dump())
    control_repository.write_audit(
        "model_config.updated",
        "model_config",
        workspace_id=workspace_id,
        resource_id="conversion",
        metadata=payload.model_dump(),
    )
    return payload


@app.get("/v1/models/actions/config", response_model=ActionConfig)
def get_action_config(workspace_id: str = Depends(workspace_from_api_key)) -> ActionConfig:
    config = _model_config_or_default(workspace_id, "actions")
    return ActionConfig(**config) if config else ActionConfig()


@app.put("/v1/models/actions/config", response_model=ActionConfig)
def update_action_config(
    payload: ActionConfig,
    workspace_id: str = Depends(workspace_from_api_key),
) -> ActionConfig:
    repository.save_model_config(workspace_id, "actions", payload.model_dump())
    control_repository.write_audit(
        "model_config.updated",
        "model_config",
        workspace_id=workspace_id,
        resource_id="actions",
        metadata=payload.model_dump(),
    )
    return payload


@app.get("/v1/models/ltv/config", response_model=LTVConfig)
def get_ltv_config(workspace_id: str = Depends(workspace_from_api_key)) -> LTVConfig:
    config = _model_config_or_default(workspace_id, "ltv")
    return LTVConfig(**config) if config else LTVConfig()


@app.put("/v1/models/ltv/config", response_model=LTVConfig)
def update_ltv_config(
    payload: LTVConfig,
    workspace_id: str = Depends(workspace_from_api_key),
) -> LTVConfig:
    repository.save_model_config(workspace_id, "ltv", payload.model_dump())
    control_repository.write_audit(
        "model_config.updated",
        "model_config",
        workspace_id=workspace_id,
        resource_id="ltv",
        metadata=payload.model_dump(),
    )
    return payload


@app.get("/v1/models/anomalies/config", response_model=AnomalyConfig)
def get_anomaly_config(workspace_id: str = Depends(workspace_from_api_key)) -> AnomalyConfig:
    config = _model_config_or_default(workspace_id, "anomalies")
    return AnomalyConfig(**config) if config else AnomalyConfig()


@app.put("/v1/models/anomalies/config", response_model=AnomalyConfig)
def update_anomaly_config(
    payload: AnomalyConfig,
    workspace_id: str = Depends(workspace_from_api_key),
) -> AnomalyConfig:
    repository.save_model_config(workspace_id, "anomalies", payload.model_dump())
    control_repository.write_audit(
        "model_config.updated",
        "model_config",
        workspace_id=workspace_id,
        resource_id="anomalies",
        metadata=payload.model_dump(),
    )
    return payload


@app.get("/v1/modules", response_model=list[ModuleSummary])
def list_modules(workspace_id: str = Depends(workspace_from_api_key)) -> list[ModuleSummary]:
    return _module_summaries(workspace_id)


@app.put("/v1/modules/{module_key}", response_model=ModuleSummary)
def update_module(
    module_key: str,
    payload: ModuleToggleIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> ModuleSummary:
    definition = get_module_definition(module_key)
    if definition is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="module not found")
    if definition.availability == "locked":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="module is not available for this workspace")
    repository.set_module_enabled(workspace_id, module_key, payload.enabled)
    control_repository.write_audit(
        "module.updated",
        "workspace_module",
        workspace_id=workspace_id,
        resource_id=module_key,
        metadata={"enabled": payload.enabled},
    )
    return next(item for item in _module_summaries(workspace_id) if item.key == module_key)


@app.get("/v1/activation", response_model=ActivationMetrics)
def activation(workspace_id: str = Depends(workspace_from_api_key)) -> ActivationMetrics:
    churn_config = _model_config_or_default(workspace_id, "churn")
    metrics = repository.activation_metrics(workspace_id, positive_event=str(churn_config.get("positive_event", "subscription_cancelled")))
    required_positive = settings.min_training_positive_outcomes
    required_negative = settings.min_training_negative_outcomes
    positive_progress = metrics["positive_outcomes"] / required_positive if required_positive else 1.0
    negative_progress = metrics["negative_outcomes"] / required_negative if required_negative else 1.0
    metrics.update(
        {
            "required_positive_outcomes": required_positive,
            "required_negative_outcomes": required_negative,
            "training_progress_pct": round(min(1.0, positive_progress, negative_progress) * 100, 2),
            "training_ready": positive_progress >= 1 and negative_progress >= 1,
        }
    )
    return ActivationMetrics(**metrics)


@app.post("/v1/code-connections", response_model=CodeConnectionSummary, status_code=status.HTTP_201_CREATED)
def create_code_connection(
    payload: CodeConnectionCreateIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> CodeConnectionSummary:
    if not payload.read_only_consent:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="read_only_consent must be explicitly confirmed",
        )
    if payload.consent_expires_at:
        expiry = payload.consent_expires_at if payload.consent_expires_at.tzinfo else payload.consent_expires_at.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="consent_expires_at must be in the future")
    if any(part == ".." for part in payload.ref.replace("\\", "/").split("/")):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="repository ref is invalid")
    try:
        validate_github_repository_url(payload.repository_url)
        record = repository.create_code_connection(
            workspace_id,
            payload.repository_url.strip().rstrip("/"),
            payload.ref,
            payload.include_paths,
            payload.consent_expires_at,
        )
    except RepositoryScanError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except Exception as exc:
        if "uq_code_connection_workspace_repo" in str(exc):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="repository connection already exists") from exc
        raise
    control_repository.write_audit(
        "code_connection.created",
        "code_connection",
        workspace_id=workspace_id,
        resource_id=record.id,
        metadata={"provider": record.provider, "read_only": True, "include_paths": payload.include_paths},
    )
    return _code_connection_summary(record)


@app.get("/v1/code-connections", response_model=list[CodeConnectionSummary])
def list_code_connections(workspace_id: str = Depends(workspace_from_api_key)) -> list[CodeConnectionSummary]:
    return [_code_connection_summary(record) for record in repository.list_code_connections(workspace_id)]


@app.delete("/v1/code-connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_code_connection(connection_id: UUID, workspace_id: str = Depends(workspace_from_api_key)) -> None:
    if not repository.revoke_code_connection(workspace_id, str(connection_id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="code connection not found")
    control_repository.write_audit(
        "code_connection.revoked",
        "code_connection",
        workspace_id=workspace_id,
        resource_id=str(connection_id),
    )


@app.post("/v1/code-scans", response_model=CodeScanSummary, status_code=status.HTTP_201_CREATED)
def create_code_scan(
    payload: CodeScanCreateIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> CodeScanSummary:
    connection = repository.code_connection(workspace_id, str(payload.connection_id))
    if connection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="code connection not found")
    if connection.consent_status != "active" or not connection.read_only_confirmed:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="read-only repository consent is not active")
    if connection.consent_expires_at:
        expiry = connection.consent_expires_at if connection.consent_expires_at.tzinfo else connection.consent_expires_at.replace(tzinfo=UTC)
        if expiry <= datetime.now(UTC):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="read-only repository consent has expired")
    scan = repository.create_code_scan(workspace_id, connection.id, connection.ref)
    try:
        result = scan_github_repository(
            connection.repository_url,
            connection.ref,
            list(connection.include_paths or []),
            payload.access_token,
        )
        for finding in result.findings:
            repository.create_code_finding(
                workspace_id,
                scan.id,
                finding.event_name,
                finding.category,
                finding.file_path,
                finding.line_number,
                finding.language,
                finding.confidence,
                finding.evidence,
                finding.suggested_modules,
            )
        completed = repository.complete_code_scan(workspace_id, scan.id, result.files_scanned, len(result.findings))
        assert completed is not None
        control_repository.write_audit(
            "code_scan.completed",
            "code_scan",
            workspace_id=workspace_id,
            resource_id=scan.id,
            metadata={"files_scanned": result.files_scanned, "findings_count": len(result.findings)},
        )
        return _code_scan_summary(completed)
    except RepositoryScanError as exc:
        failed = repository.fail_code_scan(workspace_id, scan.id, str(exc))
        assert failed is not None
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except Exception:
        logger.exception("read-only code scan failed", extra={"workspace_id": workspace_id, "scan_id": scan.id})
        failed = repository.fail_code_scan(workspace_id, scan.id, "repository scan failed")
        assert failed is not None
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="repository scan failed")


@app.get("/v1/code-scans", response_model=list[CodeScanSummary])
def list_code_scans(workspace_id: str = Depends(workspace_from_api_key)) -> list[CodeScanSummary]:
    return [_code_scan_summary(record) for record in repository.list_code_scans(workspace_id)]


@app.get("/v1/code-scans/{scan_id}", response_model=CodeScanSummary)
def get_code_scan(scan_id: UUID, workspace_id: str = Depends(workspace_from_api_key)) -> CodeScanSummary:
    record = repository.code_scan(workspace_id, str(scan_id))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="code scan not found")
    return _code_scan_summary(record)


@app.get("/v1/code-scans/{scan_id}/findings", response_model=list[CodeFindingSummary])
def list_code_findings(scan_id: UUID, workspace_id: str = Depends(workspace_from_api_key)) -> list[CodeFindingSummary]:
    if repository.code_scan(workspace_id, str(scan_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="code scan not found")
    return [_code_finding_summary(record) for record in repository.list_code_findings(workspace_id, str(scan_id))]


@app.post("/v1/code-scans/{scan_id}/findings/{finding_id}/approve", response_model=CodeFindingSummary)
def approve_code_finding(
    scan_id: UUID,
    finding_id: UUID,
    payload: CodeFindingApprovalIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> CodeFindingSummary:
    findings = repository.list_code_findings(workspace_id, str(scan_id))
    finding = next((item for item in findings if item.id == str(finding_id)), None)
    if finding is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="code finding not found")
    if payload.module_key not in (finding.suggested_modules or []) and payload.module_key != "event_discovery":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="module is not suggested for this event")
    approved = repository.approve_code_finding(workspace_id, str(scan_id), str(finding_id), payload.module_key)
    assert approved is not None
    if payload.module_key in {"churn", "conversion"}:
        model_name = payload.module_key
        config_type = ChurnConfig if model_name == "churn" else ConversionConfig
        config = config_type(**_model_config_or_default(workspace_id, model_name))
        config = config.model_copy(update={"positive_event": finding.event_name})
        repository.save_model_config(workspace_id, model_name, config.model_dump())
    elif payload.module_key == "ltv":
        config = LTVConfig(**_model_config_or_default(workspace_id, "ltv"))
        config = config.model_copy(update={"revenue_event": finding.event_name})
        repository.save_model_config(workspace_id, "ltv", config.model_dump())
    if payload.module_key != "event_discovery":
        repository.set_module_enabled(workspace_id, payload.module_key, True)
    control_repository.write_audit(
        "code_finding.approved",
        "code_finding",
        workspace_id=workspace_id,
        resource_id=str(finding_id),
        metadata={"event_name": finding.event_name, "module_key": payload.module_key},
    )
    return _code_finding_summary(approved)


def _integration_summary(record: Any) -> IntegrationSummary:
    return IntegrationSummary(
        integration_id=UUID(record.id),
        provider=record.provider,
        name=record.name,
        config=redact_sensitive_config(record.config or {}),
        secret_configured=bool(record.secret_hash or record.secret_ciphertext),
        enabled=record.enabled,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _integration_secret(record: Any, override: str | None = None) -> str | None:
    if override:
        return override
    return decrypt_integration_secret(record.secret_ciphertext, settings.events_kms_key_id, settings.aws_region)


def _integration_adapter(record: Any) -> Any:
    try:
        return build_adapter(record.provider, record.config or {})
    except AdapterError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


def _adapter_http_error(exc: AdapterError) -> HTTPException:
    code = exc.status_code if exc.status_code in {401, 403, 404, 429} else status.HTTP_502_BAD_GATEWAY
    return HTTPException(status_code=code, detail=str(exc))


def _hubspot_signature_valid(record: Any, request: Request, payload: bytes, secret: str) -> bool:
    signature_v3 = request.headers.get("x-hubspot-signature-v3")
    timestamp_header = request.headers.get("x-hubspot-request-timestamp")
    uri = str((record.config or {}).get("webhook_url") or request.url)
    if signature_v3 and timestamp_header:
        try:
            timestamp = int(timestamp_header)
        except ValueError:
            return False
        if abs(time.time() * 1000 - timestamp) > 300_000:
            return False
        raw = f"{request.method}{uri}{payload.decode('utf-8')}{timestamp}".encode()
        expected = base64.b64encode(hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest()).decode("ascii")
        return hmac.compare_digest(expected, signature_v3)
    signature_v2 = request.headers.get("x-hubspot-signature")
    if signature_v2:
        version = request.headers.get("x-hubspot-signature-version", "v1").lower()
        if version == "v2":
            raw = f"{secret}{request.method}{uri}{payload.decode('utf-8')}".encode()
        else:
            raw = secret.encode("utf-8") + payload
        expected = hashlib.sha256(raw).hexdigest()
        return hmac.compare_digest(expected, signature_v2)
    return False


def _integration_webhook_signature_valid(record: Any, request: Request, payload: bytes, secret: str) -> bool:
    if record.provider == "stripe":
        return verify_webhook_signature(payload, request.headers.get("stripe-signature"), secret)
    if record.provider == "hubspot":
        return _hubspot_signature_valid(record, request, payload, secret)
    signature_header = str((record.config or {}).get("signature_header") or "x-dodomeki-signature")
    received = request.headers.get(signature_header)
    if not received:
        return False
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", received)


@app.get("/v1/integrations", response_model=list[IntegrationSummary])
def list_integrations(workspace_id: str = Depends(workspace_from_api_key)) -> list[IntegrationSummary]:
    return [_integration_summary(record) for record in repository.list_integrations(workspace_id)]


@app.post("/v1/integrations", response_model=IntegrationSummary, status_code=status.HTTP_201_CREATED)
def create_integration(
    payload: IntegrationCreateIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> IntegrationSummary:
    _check_quota(workspace_id, "integrations")
    if payload.provider == "generic_webhook" and "url" not in payload.config:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="generic_webhook requires config.url")
    sensitive_config_path = find_sensitive_config_key(payload.config)
    if sensitive_config_path:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"credential-like field is not accepted in integration config: {sensitive_config_path}; use secret",
        )
    if payload.provider in ADAPTERS and not payload.secret:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"{payload.provider} requires secret")
    config = dict(payload.config)
    config.pop("secret", None)
    try:
        build_adapter(payload.provider, config)
    except AdapterError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    secret_hash = hashlib.sha256(payload.secret.encode("utf-8")).hexdigest() if payload.secret else None
    try:
        secret_ciphertext = (
            encrypt_integration_secret(payload.secret, settings.events_kms_key_id, settings.aws_region)
            if payload.secret
            else None
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if payload.provider in ADAPTERS and settings.environment not in {"local", "development", "ci"} and not secret_ciphertext:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="integrações exigem EVENTS_KMS_KEY_ID em produção")
    try:
        integration_id = repository.create_integration(
            workspace_id,
            payload.provider,
            payload.name,
            config,
            secret_hash,
            secret_ciphertext,
        )
    except Exception as exc:
        if "uq_integration_workspace_name" in str(exc):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="integration name already exists") from exc
        raise
    record = repository.integration(workspace_id, integration_id)
    assert record is not None
    control_repository.write_audit(
        "integration.created",
        "integration",
        workspace_id=workspace_id,
        resource_id=integration_id,
        metadata={"provider": payload.provider, "name": payload.name},
    )
    return _integration_summary(record)


@app.post("/v1/integrations/{integration_id}/test", response_model=IntegrationTestResponse)
def test_integration(
    integration_id: UUID,
    payload: IntegrationTestIn | None = None,
    workspace_id: str = Depends(workspace_from_api_key),
) -> IntegrationTestResponse:
    record = repository.integration(workspace_id, str(integration_id))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    if not record.enabled:
        return IntegrationTestResponse(integration_id=integration_id, status="disabled", detail="integração desabilitada")
    if record.provider not in ADAPTERS:
        return IntegrationTestResponse(integration_id=integration_id, status="ready", detail="configuração validada; conector pronto")
    try:
        secret = _integration_secret(record, payload.secret if payload else None)
        if not secret and record.provider in {"generic_webhook", "posthog", "segment", "rudderstack"}:
            return IntegrationTestResponse(
                integration_id=integration_id,
                status="ready",
                detail="configuração validada; o teste remoto será executado quando a credencial estiver disponível",
            )
        if not secret:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="credencial não disponível para teste")
        detail = _integration_adapter(record).test_connection(secret)
    except AdapterError as exc:
        raise _adapter_http_error(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return IntegrationTestResponse(integration_id=integration_id, status="ready", detail=detail)


@app.post("/v1/integrations/{integration_id}/sync", response_model=IntegrationSyncResponse)
def sync_integration(
    integration_id: UUID,
    payload: IntegrationSyncIn | None = None,
    workspace_id: str = Depends(workspace_from_api_key),
) -> IntegrationSyncResponse:
    record = repository.integration(workspace_id, str(integration_id))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    if record.provider not in ADAPTERS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="provider não possui adapter")
    if not record.enabled:
        return IntegrationSyncResponse(integration_id=integration_id, provider=record.provider, status="disabled", detail="integração desabilitada")
    if record.provider not in {"sentry", "stripe", "hubspot"}:
        return IntegrationSyncResponse(
            integration_id=integration_id,
            provider=record.provider,
            status="unsupported",
            detail=f"{record.provider} é um destino de eventos; use /dispatch ou o endpoint webhook de entrada.",
        )
    request_payload = payload or IntegrationSyncIn()
    try:
        secret = _integration_secret(record, request_payload.secret)
        if not secret:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="credencial não disponível para sync")
        result = _integration_adapter(record).pull_events(secret, cursor=request_payload.cursor, limit=request_payload.limit)
    except AdapterError as exc:
        raise _adapter_http_error(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    imported = 0
    for event in result.events:
        imported += int(
            _save_event(
                EventIn(
                    event_id=event.event_id,
                    user_id=event.user_id,
                    event=event.event,
                    timestamp=event.timestamp,
                    properties=event.properties,
                ),
                workspace_id,
                event.event_id,
            )
        )
    return IntegrationSyncResponse(
        integration_id=integration_id,
        provider=record.provider,
        status="completed",
        imported=imported,
        skipped=result.skipped,
        next_cursor=result.next_cursor,
        detail=result.detail,
    )


@app.post("/v1/integrations/{integration_id}/dispatch", response_model=IntegrationDispatchResponse)
def dispatch_integration(
    integration_id: UUID,
    payload: IntegrationDispatchIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> IntegrationDispatchResponse:
    record = repository.integration(workspace_id, str(integration_id))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    if record.provider not in {"generic_webhook", "posthog", "segment", "rudderstack", "hubspot", "himetrica"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="provider não possui dispatch de eventos")
    if not record.enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="integração desabilitada")
    try:
        secret = _integration_secret(record, payload.secret)
        if not secret:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="credencial não disponível para dispatch")
        events = []
        for item in payload.events:
            _check_event_size(item)
            events.append(AdapterEvent(item.event_id, item.user_id, item.event, item.timestamp, item.properties))
        adapter = _integration_adapter(record)
        if not hasattr(adapter, "push_events"):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="provider não possui dispatch de eventos")
        dispatched = adapter.push_events(events, secret)
    except AdapterError as exc:
        raise _adapter_http_error(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    return IntegrationDispatchResponse(
        integration_id=integration_id,
        provider=record.provider,
        dispatched=dispatched,
        detail=f"{dispatched} evento(s) enviado(s) ao {record.provider}.",
    )


@app.post("/v1/integrations/{integration_id}/webhook", response_model=IntegrationWebhookResponse)
async def receive_integration_webhook(
    integration_id: UUID,
    request: Request,
) -> IntegrationWebhookResponse:
    """Receive signed events from an external provider without a workspace API key."""

    record = repository.integration_by_id(str(integration_id))
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    if not record.enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="integração desabilitada")
    secret = _integration_secret(record)
    if not secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="credencial não disponível para webhook")
    payload = await request.body()
    if len(payload) > settings.event_payload_limit_bytes * settings.max_batch_events:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="webhook payload exceeds configured limit")
    if not _integration_webhook_signature_valid(record, request, payload, secret):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid integration webhook signature")
    try:
        decoded = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid integration webhook payload") from exc
    result = normalize_provider_events(record.provider, decoded, record.config or {})
    if len(result.events) + result.skipped > settings.max_batch_events:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="webhook event batch exceeds configured limit")
    imported = 0
    for event in result.events:
        imported += int(
            _save_event(
                EventIn(
                    event_id=event.event_id,
                    user_id=event.user_id,
                    event=event.event,
                    timestamp=event.timestamp,
                    properties=event.properties,
                ),
                record.workspace_id,
                event.event_id,
            )
        )
    if result.events and imported == 0 and result.skipped == 0:
        webhook_status = "duplicate"
    elif imported:
        webhook_status = "accepted"
    else:
        webhook_status = "ignored"
    return IntegrationWebhookResponse(
        integration_id=integration_id,
        provider=record.provider,
        status=webhook_status,
        imported=imported,
        skipped=result.skipped,
        detail=result.detail,
    )


@app.delete("/v1/integrations/{integration_id}")
def delete_integration(
    integration_id: UUID,
    workspace_id: str = Depends(workspace_from_api_key),
) -> dict[str, str]:
    if not repository.disable_integration(workspace_id, str(integration_id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    control_repository.write_audit(
        "integration.disabled",
        "integration",
        workspace_id=workspace_id,
        resource_id=str(integration_id),
    )
    return {"integration_id": str(integration_id), "status": "disabled"}


@app.post("/v1/webhooks", response_model=WebhookCreated, status_code=status.HTTP_201_CREATED)
def create_webhook(
    payload: WebhookCreateIn,
    workspace_id: str = Depends(workspace_from_api_key),
) -> WebhookCreated:
    try:
        validate_webhook_url(
            payload.url,
            environment=settings.environment,
            resolve_dns=settings.environment != "local",
        )
    except WebhookURLValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    _check_quota(workspace_id, "webhooks")
    secret = f"whsec_{secrets.token_urlsafe(32)}"
    webhook_id = repository.create_webhook(
        workspace_id,
        payload.url,
        secret,
        payload.event_types,
        payload.threshold,
    )
    control_repository.write_audit(
        "webhook.created",
        "webhook",
        workspace_id=workspace_id,
        resource_id=webhook_id,
        metadata={"url": payload.url, "event_types": payload.event_types, "threshold": payload.threshold},
    )
    return WebhookCreated(
        webhook_id=UUID(webhook_id),
        url=payload.url,
        event_types=payload.event_types,
        threshold=payload.threshold,
        secret=secret,
    )


@app.get("/v1/webhooks", response_model=list[WebhookSummary])
def list_webhooks(workspace_id: str = Depends(workspace_from_api_key)) -> list[WebhookSummary]:
    return [
        WebhookSummary(
            webhook_id=UUID(record.id),
            url=record.url,
            event_types=record.event_types,
            threshold=record.threshold,
            enabled=record.enabled,
        )
        for record in repository.list_webhooks(workspace_id)
    ]


@app.get("/v1/webhooks/deliveries", response_model=list[WebhookDeliverySummary])
def list_webhook_deliveries(
    workspace_id: str = Depends(workspace_from_api_key),
) -> list[WebhookDeliverySummary]:
    return [
        WebhookDeliverySummary(
            delivery_id=UUID(record.id),
            webhook_id=UUID(record.webhook_id),
            event_type=record.event_type,
            status=record.status,
            attempt_count=record.attempt_count,
            last_error=record.last_error,
            created_at=record.created_at,
            delivered_at=record.delivered_at,
        )
        for record in repository.list_webhook_deliveries(workspace_id)
    ]


@app.post("/v1/webhooks/deliveries/{delivery_id}/replay", response_model=WebhookDeliverySummary)
def replay_webhook_delivery(
    delivery_id: UUID,
    workspace_id: str = Depends(workspace_from_api_key),
) -> WebhookDeliverySummary:
    record = repository.webhook_delivery(str(delivery_id))
    if record is None or record.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="delivery not found")
    repository.update_webhook_delivery(
        str(delivery_id),
        attempt_count=0,
        status="pending",
        next_attempt_at=None,
        last_error=None,
        delivered_at=None,
    )
    control_repository.write_audit(
        "webhook_delivery.replayed",
        "webhook_delivery",
        workspace_id=workspace_id,
        resource_id=str(delivery_id),
    )
    if webhook_queue:
        webhook_queue.publish({"delivery_id": str(delivery_id)})
    refreshed = repository.webhook_delivery(str(delivery_id))
    assert refreshed is not None
    return WebhookDeliverySummary(
        delivery_id=UUID(refreshed.id),
        webhook_id=UUID(refreshed.webhook_id),
        event_type=refreshed.event_type,
        status=refreshed.status,
        attempt_count=refreshed.attempt_count,
        last_error=refreshed.last_error,
        created_at=refreshed.created_at,
        delivered_at=refreshed.delivered_at,
    )


@app.get("/v1/usage", response_model=UsageSummary)
def usage(workspace_id: str = Depends(workspace_from_api_key)) -> UsageSummary:
    current = _billing_cycle_usage(workspace_id)
    plan = repository.workspace_plan(workspace_id)
    limits = PLAN_LIMITS.get(plan, PLAN_LIMITS["developer"])
    user_count = repository.count_identified_users(workspace_id)
    integration_count = repository.count_integrations(workspace_id)
    return UsageSummary(
        plan=plan,
        events=current["events"],
        predictions=current["predictions"],
        event_limit=limits["events"],
        prediction_limit=limits["predictions"],
        user_count=user_count,
        user_limit=limits["users"],
        integration_count=integration_count,
        integration_limit=limits["integrations"],
        retention_days=limits["retention_days"],
    )


@app.get("/v1/billing/subscription", response_model=BillingSubscriptionSummary)
def billing_subscription(workspace_id: str = Depends(workspace_from_api_key)) -> BillingSubscriptionSummary:
    record = repository.subscription(workspace_id)
    return BillingSubscriptionSummary(
        workspace_id=workspace_id,
        plan=record.plan,
        status=record.status,
        provider=record.provider,
        current_period_start=record.current_period_start,
        current_period_end=record.current_period_end,
        billing_enabled=record.provider != "none",
        cancel_at_period_end=record.cancel_at_period_end,
    )


@app.put("/v1/workspaces/{workspace_id}/billing", response_model=BillingSubscriptionSummary)
def update_billing_plan(
    workspace_id: str,
    payload: BillingPlanUpdateIn,
    user_id: str = Depends(admin_user_id),
) -> BillingSubscriptionSummary:
    _require_workspace_admin(workspace_id, user_id)
    if settings.environment == "production":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Production subscriptions must be changed through Stripe Checkout or the billing portal",
        )
    current = repository.subscription(workspace_id)
    if current.provider == "stripe" and payload.plan != current.plan:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stripe-managed subscriptions must be changed through checkout or the billing portal",
        )
    record = repository.set_subscription_plan(workspace_id, payload.plan)
    control_repository.write_audit(
        "billing.plan_changed",
        "billing_subscription",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=workspace_id,
        metadata={"plan": payload.plan, "provider": record.provider},
    )
    return BillingSubscriptionSummary(
        workspace_id=workspace_id,
        plan=record.plan,
        status=record.status,
        provider=record.provider,
        current_period_start=record.current_period_start,
        current_period_end=record.current_period_end,
        billing_enabled=record.provider != "none",
        cancel_at_period_end=record.cancel_at_period_end,
    )


@app.post(
    "/v1/workspaces/{workspace_id}/billing/checkout",
    response_model=BillingCheckoutResponse,
)
def create_billing_checkout(
    workspace_id: str,
    payload: BillingCheckoutIn,
    user_id: str = Depends(admin_user_id),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> BillingCheckoutResponse:
    _require_workspace_admin(workspace_id, user_id)
    client = _stripe_client()
    price_id = _stripe_price_ids().get(payload.plan)
    if client is None or not price_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stripe billing is not configured for this environment",
        )
    record = repository.subscription(workspace_id)
    if record.provider == "stripe" and record.status != "canceled":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This workspace already has a Stripe subscription; use the billing portal",
        )
    customer_id = record.external_customer_id
    try:
        if not customer_id:
            customer = client.create_customer(workspace_id=workspace_id)
            customer_id = str(customer.get("id", ""))
        if not customer_id:
            raise StripeError("Stripe did not return a customer id")
        if not record.external_customer_id:
            repository.set_stripe_customer(workspace_id, customer_id)
        session = client.create_checkout_session(
            workspace_id=workspace_id,
            customer_id=customer_id,
            price_id=price_id,
            plan=payload.plan,
            success_url=settings.stripe_success_url,
            cancel_url=settings.stripe_cancel_url,
            idempotency_key=idempotency_key or f"checkout:{workspace_id}:{payload.plan}:{uuid4().hex}",
        )
    except StripeError as exc:
        logger.warning("Stripe checkout creation failed", extra={"workspace_id": workspace_id})
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Stripe checkout unavailable") from exc
    control_repository.write_audit(
        "billing.checkout_created",
        "billing_subscription",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=str(session.get("id", "")),
        metadata={"plan": payload.plan, "provider": "stripe"},
    )
    return BillingCheckoutResponse(
        session_id=str(session.get("id", "")),
        checkout_url=str(session.get("url", "")),
    )


@app.post(
    "/v1/workspaces/{workspace_id}/billing/portal",
    response_model=BillingPortalResponse,
)
def create_billing_portal(
    workspace_id: str,
    user_id: str = Depends(admin_user_id),
) -> BillingPortalResponse:
    _require_workspace_admin(workspace_id, user_id)
    client = _stripe_client()
    record = repository.subscription(workspace_id)
    if client is None or record.provider != "stripe" or not record.external_customer_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stripe billing is not active for this workspace",
        )
    try:
        portal = client.create_portal_session(
            customer_id=record.external_customer_id,
            return_url=settings.stripe_success_url,
        )
    except StripeError as exc:
        logger.warning("Stripe portal creation failed", extra={"workspace_id": workspace_id})
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Stripe portal unavailable") from exc
    return BillingPortalResponse(portal_url=str(portal.get("url", "")))


@app.post("/v1/billing/stripe/webhook", response_model=BillingWebhookResponse)
async def stripe_webhook(request: Request) -> BillingWebhookResponse:
    secret = _stripe_webhook_secret()
    payload = await request.body()
    if not secret or not verify_webhook_signature(payload, request.headers.get("stripe-signature"), secret):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid Stripe webhook signature")
    try:
        event = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid Stripe webhook payload") from exc
    event_id = str(event.get("id", "")).strip()
    event_type = str(event.get("type", "")).strip()
    if not event_id or not event_type:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Stripe event id and type are required")
    claim_status = repository.claim_stripe_event(event_id, event_type)
    if claim_status == "processed":
        return BillingWebhookResponse(status="duplicate")
    if claim_status == "in_progress":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Stripe event is already being processed")
    event_data = event.get("data")
    data = event_data.get("object", {}) if isinstance(event_data, dict) else {}
    if not isinstance(data, dict):
        repository.complete_stripe_event(event_id)
        return BillingWebhookResponse(status="ignored")
    customer_id = str(data.get("customer", "")) or None
    workspace_id = _stripe_workspace_id(data, customer_id)
    if not workspace_id:
        repository.complete_stripe_event(event_id)
        return BillingWebhookResponse(status="ignored")
    try:
        if event_type in {"customer.subscription.created", "customer.subscription.updated"}:
            items = data.get("items", {}).get("data", [])
            price_id = str(items[0].get("price", {}).get("id", "")) if items else None
            plan = next((name for name, value in _stripe_price_ids().items() if value == price_id), "developer")
            repository.sync_stripe_subscription(
                workspace_id,
                plan=plan,
                status=_stripe_subscription_status(data.get("status", "active")),
                customer_id=customer_id,
                subscription_id=str(data.get("id", "")) or None,
                price_id=price_id,
                current_period_start=unix_datetime(data.get("current_period_start")),
                current_period_end=unix_datetime(data.get("current_period_end")),
                cancel_at_period_end=bool(data.get("cancel_at_period_end", False)),
            )
        elif event_type == "customer.subscription.deleted":
            current = repository.subscription(workspace_id)
            repository.sync_stripe_subscription(
                workspace_id,
                plan=current.plan,
                status="canceled",
                customer_id=customer_id,
                subscription_id=str(data.get("id", "")) or None,
                price_id=current.external_price_id,
                current_period_start=current.current_period_start,
                current_period_end=current.current_period_end,
            )
        elif event_type == "invoice.payment_failed" and customer_id:
            current = repository.subscription(workspace_id)
            repository.sync_stripe_subscription(
                workspace_id,
                plan=current.plan,
                status="past_due",
                customer_id=customer_id,
                subscription_id=current.external_subscription_id,
                price_id=current.external_price_id,
                current_period_start=current.current_period_start,
                current_period_end=current.current_period_end,
                cancel_at_period_end=current.cancel_at_period_end,
            )
        else:
            repository.complete_stripe_event(event_id, workspace_id)
            return BillingWebhookResponse(status="ignored")
    except Exception as exc:
        repository.fail_stripe_event(event_id, str(exc))
        raise
    try:
        control_repository.write_audit(
            f"billing.stripe.{event_type}",
            "billing_subscription",
            workspace_id=workspace_id,
            resource_id=customer_id,
            metadata={"event_type": event_type},
        )
        repository.complete_stripe_event(event_id, workspace_id)
    except Exception as exc:
        repository.fail_stripe_event(event_id, str(exc))
        raise
    return BillingWebhookResponse(status="accepted")


@app.get("/v1/deployment", response_model=DeploymentSummary)
def deployment(workspace_id: str = Depends(workspace_from_api_key)) -> DeploymentSummary:
    try:
        record = repository.deployment(workspace_id)
    except SQLAlchemyError:
        logger.exception("deployment metadata unavailable; using shared fallback", extra={"workspace_id": workspace_id})
        return DeploymentSummary(
            workspace_id=workspace_id,
            isolation_mode="shared",
            endpoint_name=None,
            region=settings.aws_region,
            data_residency=settings.aws_region,
            status="shared_fallback",
        )
    return DeploymentSummary(
        workspace_id=workspace_id,
        isolation_mode=record.isolation_mode,
        endpoint_name=record.endpoint_name,
        region=record.region,
        data_residency=record.data_residency,
        status=record.status,
    )


@app.put("/v1/workspaces/{workspace_id}/deployment", response_model=DeploymentSummary)
def update_deployment(
    workspace_id: str,
    payload: DeploymentUpdateIn,
    user_id: str = Depends(admin_user_id),
) -> DeploymentSummary:
    _require_workspace_admin(workspace_id, user_id)
    if payload.isolation_mode == "dedicated" and not payload.endpoint_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="dedicated isolation requires an existing SageMaker endpoint_name",
        )
    record = repository.set_deployment(
        workspace_id,
        payload.isolation_mode,
        payload.endpoint_name,
        payload.region,
        payload.data_residency,
    )
    control_repository.write_audit(
        "deployment.updated",
        "workspace_deployment",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        resource_id=workspace_id,
        metadata=payload.model_dump(),
    )
    return DeploymentSummary(
        workspace_id=workspace_id,
        isolation_mode=record.isolation_mode,
        endpoint_name=record.endpoint_name,
        region=record.region,
        data_residency=record.data_residency,
        status=record.status,
    )


def webhook_signature(secret: str, payload: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"
