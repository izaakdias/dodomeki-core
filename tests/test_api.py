import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from services.api.app import main as api_main
from services.api.app.dependencies import control_repository, settings
from services.api.app.domain.database import AuditLogRecord, UsageDailyRecord
from services.api.app.main import app, repository
from services.cloud.cognito import CognitoAuthClient, CognitoAuthError
from services.cloud.email import EmailDeliveryError

client = TestClient(app)
HEADERS = {"x-api-key": "dev_workspace_key"}


def setup_function() -> None:
    repository.reset()


def test_event_requires_api_key() -> None:
    response = client.post("/v1/events", json={"user_id": "u1", "event": "login"})
    assert response.status_code == 401


def test_usage_and_quota_are_scoped_to_current_billing_cycle() -> None:
    old_date = (datetime.now(UTC) - timedelta(days=60)).date().isoformat()
    with repository.database.Session.begin() as session:
        session.add(UsageDailyRecord(workspace_id=settings.default_workspace_id, usage_date=old_date, events_count=49_999, predictions_count=999))
    repository.increment_usage(settings.default_workspace_id, events=3, predictions=2)

    usage = client.get("/v1/usage", headers=HEADERS)

    assert usage.status_code == 200
    assert usage.json()["events"] == 3
    assert usage.json()["predictions"] == 2


def test_api_responses_allow_dashboard_origin() -> None:
    response = client.get("/health", headers={"Origin": "http://127.0.0.1:3000"})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"


def test_readiness_reports_local_dependencies() -> None:
    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["checks"]["database"] == "ok"


def test_production_readiness_requires_stripe_configuration(monkeypatch) -> None:
    monkeypatch.setattr(api_main.settings, "environment", "production")
    monkeypatch.setattr(api_main.settings, "stripe_secret_key", None)
    monkeypatch.setattr(api_main.settings, "stripe_secret_arn", None)
    monkeypatch.setattr(api_main.settings, "stripe_webhook_secret", None)
    monkeypatch.setattr(api_main.settings, "stripe_webhook_secret_arn", None)
    monkeypatch.setattr(api_main.settings, "stripe_price_ids_json", "{}")
    api_main._stripe_client.cache_clear()
    api_main._stripe_webhook_secret.cache_clear()

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["billing"] == "error"

    api_main._stripe_client.cache_clear()
    api_main._stripe_webhook_secret.cache_clear()


def test_production_readiness_allows_explicitly_disabled_stripe(monkeypatch) -> None:
    monkeypatch.setattr(api_main.settings, "environment", "production")
    monkeypatch.setattr(api_main.settings, "stripe_billing_enabled", False)

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["checks"]["billing"] == "disabled"


def test_signup_waitlist_blocks_public_access(monkeypatch) -> None:
    monkeypatch.setattr(api_main.settings, "auth_signup_mode", "waitlist")

    config = client.get("/v1/auth/config")
    response = client.post(
        "/v1/auth/signup",
        json={"email": "pilot@example.com", "password": "Password!12345"},
    )

    assert config.status_code == 200
    assert config.json() == {"signup_mode": "waitlist"}
    assert response.status_code == 403
    assert "fila de espera" in response.json()["detail"]


def test_waitlist_request_records_hashed_email(monkeypatch) -> None:
    monkeypatch.setattr(api_main.settings, "auth_signup_mode", "waitlist")

    response = client.post("/v1/auth/waitlist", json={"email": "Pilot@Example.com"})

    assert response.status_code == 202
    assert response.json() == {"status": "waitlisted"}
    with control_repository.database.Session() as session:
        record = session.scalar(
            select(AuditLogRecord)
            .where(AuditLogRecord.action == "auth.waitlist_requested")
            .order_by(AuditLogRecord.created_at.desc())
        )
    assert record is not None
    assert record.resource_id == api_main._auth_email_fingerprint("pilot@example.com")
    assert "email" not in record.audit_metadata


def test_waitlist_request_sends_confirmation(monkeypatch) -> None:
    class FakeEmailClient:
        recipient = None

        def send_waitlist_confirmation(self, recipient: str) -> None:
            self.recipient = recipient

    fake_client = FakeEmailClient()
    monkeypatch.setattr(api_main, "email_client", fake_client)

    response = client.post("/v1/auth/waitlist", json={"email": "Pilot@Example.com"})

    assert response.status_code == 202
    assert fake_client.recipient == "pilot@example.com"


def test_waitlist_request_returns_gateway_error_when_email_fails(monkeypatch) -> None:
    class FailingEmailClient:
        def send_waitlist_confirmation(self, recipient: str) -> None:
            raise EmailDeliveryError("MessageRejected", "SES rejected the message")

    monkeypatch.setattr(api_main, "email_client", FailingEmailClient())

    response = client.post("/v1/auth/waitlist", json={"email": "Pilot@Example.com"})

    assert response.status_code == 502
    assert "e-mail de confirmação" in response.json()["detail"]


def test_signup_allowlist_matches_normalized_email(monkeypatch) -> None:
    monkeypatch.setattr(api_main.settings, "auth_signup_mode", "allowlist")
    monkeypatch.setattr(api_main.settings, "auth_signup_allowed_emails", "pilot@example.com")

    assert api_main._auth_signup_allowed(" PILOT@EXAMPLE.COM ") is True
    assert api_main._auth_signup_allowed("other@example.com") is False


def test_public_payload_rejects_known_pii_fields() -> None:
    event = client.post(
        "/v1/events",
        headers=HEADERS,
        json={"user_id": "u1", "event": "signup", "properties": {"email": "redacted@example.invalid"}},
    )
    identify = client.post(
        "/v1/identify",
        headers=HEADERS,
        json={"user_id": "u1", "traits": {"phone_number": "redacted"}},
    )

    assert event.status_code == 422
    assert identify.status_code == 422


def test_dev_api_key_is_local_only() -> None:
    original_environment = settings.environment
    settings.environment = "staging"
    try:
        response = client.post(
            "/v1/events",
            headers=HEADERS,
            json={"user_id": "u1", "event": "login"},
        )
        assert response.status_code == 401
    finally:
        settings.environment = original_environment


def test_event_is_persisted_and_duplicate_is_idempotent() -> None:
    event = {"event_id": "evt_1", "user_id": "u1", "event": "payment_failed"}
    first = client.post("/v1/events", headers=HEADERS, json=event)
    duplicate = client.post(
        "/v1/events",
        headers={**HEADERS, "Idempotency-Key": "evt_1"},
        json=event,
    )
    assert first.status_code == 202
    assert first.json()["status"] == "accepted"
    assert duplicate.status_code == 202
    assert duplicate.json()["status"] == "duplicate"

    prediction = client.get("/v1/predict/churn/u1", headers=HEADERS)
    assert prediction.status_code == 200
    body = prediction.json()
    assert body["model_version"] == "churn_baseline_v0"
    assert body["engine_state"] == "cold_start"
    assert any(reason["feature"] == "payment_failures_90d" for reason in body["reasons"])


def test_sagemaker_failure_is_recorded_as_baseline_fallback(monkeypatch) -> None:
    class UnavailableSageMaker:
        endpoint_name = "production-churn"

        def score(self, _features):
            raise api_main.SageMakerInferenceError("endpoint unavailable")

    monkeypatch.setattr(api_main, "_sagemaker_for_workspace", lambda _workspace_id: UnavailableSageMaker())

    response = client.get("/v1/predict/churn/u1", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["model_version"] == "churn_baseline_v0"
    assert response.json()["engine_state"] == "baseline"


def test_batch_accepts_partial_duplicates() -> None:
    response = client.post(
        "/v1/events/batch",
        headers=HEADERS,
        json={
            "events": [
                {"event_id": "evt_1", "user_id": "u1", "event": "login"},
                {"event_id": "evt_1", "user_id": "u1", "event": "login"},
                {"event_id": "evt_2", "user_id": "u2", "event": "feature_used"},
            ]
        },
    )
    assert response.status_code == 202
    assert [item["status"] for item in response.json()["items"]] == [
        "accepted",
        "duplicate",
        "accepted",
    ]


def test_duplicate_unprocessed_event_can_republish_to_queue(monkeypatch) -> None:
    published: list[dict[str, str]] = []

    class FakeQueue:
        def publish(self, message: dict[str, str]) -> None:
            published.append(message)

    monkeypatch.setattr(api_main, "event_queue", FakeQueue())
    first = client.post(
        "/v1/events",
        headers=HEADERS,
        json={"event_id": "evt_queue_republish", "user_id": "u1", "event": "login"},
    )
    duplicate = client.post(
        "/v1/events",
        headers=HEADERS,
        json={"event_id": "evt_queue_republish", "user_id": "u1", "event": "login"},
    )

    assert first.status_code == 202
    assert duplicate.status_code == 202
    assert [message["event_id"] for message in published] == [
        "evt_queue_republish",
        "evt_queue_republish",
    ]


def test_identify_config_outcome_webhook_and_usage() -> None:
    identify = client.post(
        "/v1/identify",
        headers=HEADERS,
        json={"user_id": "u1", "traits": {"plan": "pro", "account_age_days": 180}},
    )
    config = client.put(
        "/v1/models/churn/config",
        headers=HEADERS,
        json={
            "label_type": "event",
            "positive_event": "subscription_cancelled",
            "prediction_window_days": 30,
            "minimum_activity_days": 7,
        },
    )
    outcome = client.post(
        "/v1/outcomes",
        headers=HEADERS,
        json={"user_id": "u1", "outcome": "subscription_cancelled"},
    )
    webhook = client.post(
        "/v1/webhooks",
        headers=HEADERS,
        json={"url": "https://customer.test/webhook", "event_types": ["churn.high"]},
    )
    usage = client.get("/v1/usage", headers=HEADERS)

    assert identify.status_code == 202
    assert config.status_code == 200
    assert config.json()["positive_event"] == "subscription_cancelled"
    assert outcome.status_code == 202
    assert webhook.status_code == 201
    assert webhook.json()["secret"].startswith("whsec_")
    assert usage.status_code == 200
    assert usage.json()["plan"] == "developer"


def test_webhook_quota_and_delivery_history(monkeypatch) -> None:
    original = api_main.PLAN_LIMITS["developer"]["webhooks"]
    api_main.PLAN_LIMITS["developer"]["webhooks"] = 1
    try:
        first = client.post(
            "/v1/webhooks",
            headers=HEADERS,
            json={"url": "https://customer.test/one", "event_types": ["churn.high"]},
        )
        second = client.post(
            "/v1/webhooks",
            headers=HEADERS,
            json={"url": "https://customer.test/two", "event_types": ["churn.high"]},
        )
        assert first.status_code == 201
        assert second.status_code == 429

        history = client.get("/v1/webhooks/deliveries", headers=HEADERS)
        assert history.status_code == 200
        assert history.json() == []
    finally:
        api_main.PLAN_LIMITS["developer"]["webhooks"] = original


def test_nonlocal_webhooks_require_https_and_public_destinations(monkeypatch) -> None:
    monkeypatch.setattr(api_main.settings, "environment", "staging")
    app.dependency_overrides[api_main.workspace_from_api_key] = lambda: "workspace_dev"

    try:
        insecure = client.post(
            "/v1/webhooks",
            headers=HEADERS,
            json={"url": "http://customer.test/webhook", "event_types": ["churn.high"]},
        )
        private = client.post(
            "/v1/webhooks",
            headers=HEADERS,
            json={"url": "https://127.0.0.1/webhook", "event_types": ["churn.high"]},
        )
    finally:
        app.dependency_overrides.pop(api_main.workspace_from_api_key, None)

    assert insecure.status_code == 422
    assert "HTTPS" in insecure.json()["detail"]
    assert private.status_code == 422
    assert "publicly routable" in private.json()["detail"]


def test_prediction_creates_high_risk_webhook_delivery() -> None:
    webhook = client.post(
        "/v1/webhooks",
        headers=HEADERS,
        json={"url": "https://customer.test/one", "event_types": ["churn.high"], "threshold": 0.7},
    )
    assert webhook.status_code == 201

    prediction = client.get("/v1/predict/churn/new-user", headers=HEADERS)
    assert prediction.status_code == 200
    assert prediction.json()["risk"] == "high"

    history = client.get("/v1/webhooks/deliveries", headers=HEADERS)
    assert history.status_code == 200
    assert history.json()[0]["event_type"] == "churn.high"
    assert history.json()[0]["status"] == "pending"


def test_dashboard_summary_and_prediction_list() -> None:
    client.post(
        "/v1/events",
        headers=HEADERS,
        json={"event_id": "evt_1", "user_id": "u1", "event": "payment_failed"},
    )
    prediction = client.get("/v1/predict/churn/u1", headers=HEADERS)
    summary = client.get("/v1/dashboard/summary", headers=HEADERS)
    recent = client.get("/v1/dashboard/predictions", headers=HEADERS)

    assert prediction.status_code == 200
    assert summary.status_code == 200
    assert summary.json()["predictions"] == 1
    assert summary.json()["users_analyzed"] == 1
    assert recent.status_code == 200
    assert recent.json()[0]["user_id"] == "u1"


def test_dashboard_churn_drivers_explain_latest_high_risk_users() -> None:
    first = client.get("/v1/predict/churn/u1", headers=HEADERS)
    second = client.get("/v1/predict/churn/u2", headers=HEADERS)

    response = client.get("/v1/dashboard/churn-drivers", headers=HEADERS)

    assert first.status_code == 200
    assert second.status_code == 200
    assert response.status_code == 200
    assert response.json()["users"] == 2
    inactivity = next(
        driver
        for driver in response.json()["drivers"]
        if driver["feature"] == "days_since_last_activity"
    )
    assert inactivity["users"] == 2
    assert inactivity["share"] == 1.0
    assert inactivity["average_impact"] > 0


def test_conversion_prediction_ranking_feedback_and_impact() -> None:
    config = client.put(
        "/v1/models/conversion/config",
        headers=HEADERS,
        json={
            "positive_event": "subscription_started",
            "action_by_intent": {"high": "offer", "medium": "demo", "low": "nurture"},
        },
    )
    conversion = client.get("/v1/predict/conversion/u1", headers=HEADERS)
    ranked = client.post(
        "/v1/rank",
        headers=HEADERS,
        json={
            "request_id": "rank_test_1",
            "context": {"country": "BR"},
            "candidates": [
                {"candidate_id": "a", "relevance": 0.4, "quality": 0.5},
                {"candidate_id": "b", "relevance": 0.9, "quality": 0.8, "availability": 1},
            ],
        },
    )
    feedback = client.post(
        "/v1/rank/feedback",
        headers=HEADERS,
        json={"request_id": "rank_test_1", "candidate_id": "b", "outcome": 1},
    )
    metrics = client.get("/v1/rank/metrics", headers=HEADERS)

    churn = client.get(
        "/v1/predict/churn/u1",
        headers=HEADERS,
    )
    outcome = client.post(
        "/v1/outcomes",
        headers=HEADERS,
        json={
            "user_id": "u1",
            "prediction_id": churn.json()["prediction_id"],
            "outcome": "subscription_cancelled",
            "value": {"mrr": 99},
        },
    )
    impact = client.get("/v1/dashboard/impact", headers=HEADERS)

    assert config.status_code == 200
    assert conversion.status_code == 200
    assert conversion.json()["prediction"] == "conversion"
    assert conversion.json()["action"] in {"offer", "demo", "nurture"}
    assert ranked.status_code == 200
    assert ranked.json()["results"][0]["candidate_id"] == "b"
    assert feedback.status_code == 202
    assert metrics.json()["positive_count"] == 1
    assert metrics.json()["requests"] == 1
    assert metrics.json()["ndcg_at_k"] == 1.0
    assert metrics.json()["map_at_k"] == 1.0
    invalid_feedback = client.post(
        "/v1/rank/feedback",
        headers=HEADERS,
        json={"request_id": "rank_test_1", "candidate_id": "missing", "outcome": 1},
    )
    assert outcome.status_code == 202
    assert impact.status_code == 200
    assert impact.json()["mrr_attributed"] == 99.0
    assert invalid_feedback.status_code == 422


def test_platform_phase_four_signals_integrations_billing_and_deployment() -> None:
    identify = client.post(
        "/v1/identify",
        headers=HEADERS,
        json={"user_id": "ltv_user", "traits": {"plan": "pro", "mrr": 99}},
    )
    assert identify.status_code == 202

    ltv = client.get("/v1/predict/ltv/ltv_user", headers=HEADERS)
    action = client.get("/v1/next-best-action/ltv_user", headers=HEADERS)
    anomaly = client.get("/v1/anomalies/ltv_user", headers=HEADERS)
    assert ltv.status_code == 200
    assert ltv.json()["predicted_ltv"] > 0
    assert ltv.json()["model_version"] == "ltv_baseline_v0"
    assert action.status_code == 200
    assert action.json()["action"]
    assert anomaly.status_code == 200
    assert anomaly.json()["status"] in {"normal", "anomalous"}

    integration = client.post(
        "/v1/integrations",
        headers=HEADERS,
        json={
            "provider": "generic_webhook",
            "name": "crm-events",
            "config": {"url": "https://customer.test/events"},
            "secret": "integration-secret-123",
        },
    )
    assert integration.status_code == 201
    integration_id = integration.json()["integration_id"]
    assert integration.json()["secret_configured"] is True
    tested = client.post(f"/v1/integrations/{integration_id}/test", headers=HEADERS)
    disabled = client.delete(f"/v1/integrations/{integration_id}", headers=HEADERS)
    assert tested.status_code == 200
    assert tested.json()["status"] == "ready"
    assert disabled.status_code == 200

    subscription = client.get("/v1/billing/subscription", headers=HEADERS)
    assert subscription.status_code == 200
    assert subscription.json()["provider"] == "none"
    usage = client.get("/v1/usage", headers=HEADERS)
    assert usage.json()["retention_days"] == 30

    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "platform_owner"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Platform SaaS"})
    workspace_id = workspace.json()["workspace_id"]
    key = client.post(
        f"/v1/workspaces/{workspace_id}/api-keys",
        headers=admin_headers,
        json={"name": "platform"},
    )
    api_key = key.json()["key"]
    plan = client.put(
        f"/v1/workspaces/{workspace_id}/billing",
        headers=admin_headers,
        json={"plan": "growth"},
    )
    deployment = client.put(
        f"/v1/workspaces/{workspace_id}/deployment",
        headers=admin_headers,
        json={"isolation_mode": "dedicated", "endpoint_name": "dedicated-churn"},
    )
    assert plan.status_code == 200
    assert plan.json()["plan"] == "growth"
    assert deployment.status_code == 200
    assert deployment.json()["status"] == "dedicated_configured"
    assert client.get("/v1/billing/subscription", headers={"X-API-Key": api_key}).json()["plan"] == "growth"


def test_stripe_checkout_requires_configuration() -> None:
    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "stripe_config_owner"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Stripe Config"})
    workspace_id = workspace.json()["workspace_id"]

    response = client.post(
        f"/v1/workspaces/{workspace_id}/billing/checkout",
        headers=admin_headers,
        json={"plan": "starter"},
    )

    assert response.status_code == 503


def test_production_rejects_manual_billing_plan_changes(monkeypatch) -> None:
    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "production_billing_owner"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Production Billing"})
    workspace_id = workspace.json()["workspace_id"]
    monkeypatch.setattr(api_main.settings, "environment", "production")
    app.dependency_overrides[api_main.admin_user_id] = lambda: "production_billing_owner"
    try:
        response = client.put(
            f"/v1/workspaces/{workspace_id}/billing",
            headers=admin_headers,
            json={"plan": "growth"},
        )
    finally:
        app.dependency_overrides.pop(api_main.admin_user_id, None)
        monkeypatch.setattr(api_main.settings, "environment", "local")

    assert response.status_code == 409
    assert "Stripe Checkout" in response.json()["detail"]


def test_stripe_checkout_does_not_grant_plan_before_webhook(monkeypatch) -> None:
    class FakeStripeClient:
        def __init__(self, _secret_key: str) -> None:
            pass

        def create_customer(self, *, workspace_id: str) -> dict[str, str]:
            return {"id": f"cus_{workspace_id}"}

        def create_checkout_session(self, **kwargs) -> dict[str, str]:
            assert kwargs["plan"] == "growth"
            assert kwargs["idempotency_key"] == "checkout-test"
            return {"id": "cs_test", "url": "https://checkout.stripe.test/cs_test"}

    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "stripe_checkout_owner"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Stripe Checkout"})
    workspace_id = workspace.json()["workspace_id"]
    monkeypatch.setattr(api_main, "StripeClient", FakeStripeClient)
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test")
    monkeypatch.setattr(settings, "stripe_price_ids_json", json.dumps({"growth": "price_growth"}))
    api_main._stripe_client.cache_clear()

    try:
        response = client.post(
            f"/v1/workspaces/{workspace_id}/billing/checkout",
            headers={**admin_headers, "Idempotency-Key": "checkout-test"},
            json={"plan": "growth"},
        )
        subscription = repository.subscription(workspace_id)
    finally:
        api_main._stripe_client.cache_clear()

    assert response.status_code == 200
    assert response.json() == {"session_id": "cs_test", "checkout_url": "https://checkout.stripe.test/cs_test"}
    assert subscription.provider == "none"
    assert subscription.external_customer_id == f"cus_{workspace_id}"
    assert subscription.plan == "developer"


def test_stripe_checkout_rejects_duplicate_active_subscription(monkeypatch) -> None:
    class FakeStripeClient:
        def __init__(self, _secret_key: str) -> None:
            pass

        def create_checkout_session(self, **_kwargs):
            raise AssertionError("duplicate checkout must not call Stripe")

    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "stripe_duplicate_owner"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Stripe Duplicate"})
    workspace_id = workspace.json()["workspace_id"]
    repository.sync_stripe_subscription(
        workspace_id,
        plan="growth",
        status="active",
        customer_id="cus_existing",
        subscription_id="sub_existing",
        price_id="price_growth",
        current_period_start=datetime.now(UTC),
        current_period_end=datetime.now(UTC) + timedelta(days=30),
    )
    monkeypatch.setattr(api_main, "StripeClient", FakeStripeClient)
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_test")
    monkeypatch.setattr(settings, "stripe_price_ids_json", json.dumps({"growth": "price_growth"}))
    api_main._stripe_client.cache_clear()

    try:
        response = client.post(
            f"/v1/workspaces/{workspace_id}/billing/checkout",
            headers=admin_headers,
            json={"plan": "growth"},
        )
    finally:
        api_main._stripe_client.cache_clear()

    assert response.status_code == 409
    assert "billing portal" in response.json()["detail"]


def test_workspace_deletion_rejects_active_stripe_subscription() -> None:
    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "billing_delete_owner"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Billing Delete"})
    workspace_id = workspace.json()["workspace_id"]
    repository.sync_stripe_subscription(
        workspace_id,
        plan="starter",
        status="active",
        customer_id="cus_delete",
        subscription_id="sub_delete",
        price_id="price_starter",
        current_period_start=datetime.now(UTC),
        current_period_end=datetime.now(UTC) + timedelta(days=30),
    )

    response = client.delete(f"/v1/workspaces/{workspace_id}", headers=admin_headers)

    assert response.status_code == 409
    assert "billing portal" in response.json()["detail"]
    assert control_repository.workspace_role(workspace_id, "billing_delete_owner") == "owner"


def test_stripe_webhook_accepts_signed_subscription_event(monkeypatch) -> None:
    secret = "whsec_test"
    timestamp = int(time.time())
    payload = json.dumps(
        {
            "id": "evt_stripe_subscription_updated",
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_test",
                    "customer": "cus_webhook",
                    "metadata": {"workspace_id": "workspace_dev"},
                    "status": "active",
                    "items": {"data": [{"price": {"id": "price_growth"}}]},
                    "current_period_start": timestamp,
                    "current_period_end": timestamp + 2_592_000,
                }
            },
        }
    ).encode()
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "stripe_webhook_secret", secret)
    monkeypatch.setattr(settings, "stripe_price_ids_json", json.dumps({"growth": "price_growth"}))
    api_main._stripe_webhook_secret.cache_clear()

    try:
        response = client.post(
            "/v1/billing/stripe/webhook",
            content=payload,
            headers={"stripe-signature": f"t={timestamp},v1={digest}"},
        )
        duplicate = client.post(
            "/v1/billing/stripe/webhook",
            content=payload,
            headers={"stripe-signature": f"t={timestamp},v1={digest}"},
        )
        subscription = repository.subscription("workspace_dev")
    finally:
        api_main._stripe_webhook_secret.cache_clear()

    assert response.status_code == 200
    assert response.json() == {"status": "accepted"}
    assert duplicate.status_code == 200
    assert duplicate.json() == {"status": "duplicate"}
    assert subscription.provider == "stripe"
    assert subscription.plan == "growth"
    assert subscription.external_subscription_id == "sub_test"


def test_stripe_webhook_requires_event_id(monkeypatch) -> None:
    secret = "whsec_test_missing_id"
    timestamp = int(time.time())
    payload = json.dumps({"type": "customer.subscription.updated", "data": {"object": {}}}).encode()
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "stripe_webhook_secret", secret)
    api_main._stripe_webhook_secret.cache_clear()

    try:
        response = client.post(
            "/v1/billing/stripe/webhook",
            content=payload,
            headers={"stripe-signature": f"t={timestamp},v1={digest}"},
        )
    finally:
        api_main._stripe_webhook_secret.cache_clear()

    assert response.status_code == 400
    assert response.json()["detail"] == "Stripe event id and type are required"


def test_stripe_webhook_retries_when_event_is_in_progress(monkeypatch) -> None:
    secret = "whsec_test_in_progress"
    timestamp = int(time.time())
    payload = json.dumps(
        {
            "id": "evt_stripe_in_progress",
            "type": "customer.subscription.updated",
            "data": {"object": {"metadata": {"workspace_id": "workspace_dev"}}},
        }
    ).encode()
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    monkeypatch.setattr(settings, "stripe_webhook_secret", secret)
    api_main._stripe_webhook_secret.cache_clear()
    monkeypatch.setattr(api_main.repository, "claim_stripe_event", lambda *args, **kwargs: "in_progress")

    try:
        response = client.post(
            "/v1/billing/stripe/webhook",
            content=payload,
            headers={"stripe-signature": f"t={timestamp},v1={digest}"},
        )
    finally:
        api_main._stripe_webhook_secret.cache_clear()

    assert response.status_code == 409
    assert response.json()["detail"] == "Stripe event is already being processed"


def test_deployment_falls_back_when_metadata_is_unavailable(monkeypatch) -> None:
    def fail(_workspace_id: str) -> None:
        raise SQLAlchemyError("metadata table unavailable")

    monkeypatch.setattr(api_main.repository, "deployment", fail)

    response = client.get("/v1/deployment", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["status"] == "shared_fallback"
    assert response.json()["region"] == "sa-east-1"


def test_integration_rejects_credentials_inside_config() -> None:
    response = client.post(
        "/v1/integrations",
        headers=HEADERS,
        json={
            "provider": "posthog",
            "name": "unsafe-posthog",
            "config": {"host": "https://app.posthog.com", "api_key": "should-not-persist"},
        },
    )
    assert response.status_code == 422
    assert "use secret" in response.json()["detail"]


def test_outcome_rejects_prediction_from_another_user() -> None:
    prediction = client.get("/v1/predict/churn/u1", headers=HEADERS)
    assert prediction.status_code == 200

    outcome = client.post(
        "/v1/outcomes",
        headers=HEADERS,
        json={
            "user_id": "u2",
            "prediction_id": prediction.json()["prediction_id"],
            "outcome": "subscription_cancelled",
        },
    )

    assert outcome.status_code == 422


def test_workspace_export_and_owner_delete() -> None:
    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "owner_delete"}
    workspace = client.post(
        "/v1/workspaces",
        headers=admin_headers,
        json={"name": "Delete Me"},
    )
    workspace_id = workspace.json()["workspace_id"]
    exported = client.get(f"/v1/workspaces/{workspace_id}/export", headers=admin_headers)
    deleted = client.delete(f"/v1/workspaces/{workspace_id}", headers=admin_headers)

    assert exported.status_code == 200
    assert exported.json()["workspace"]["id"] == workspace_id
    assert "key_hash" not in str(exported.json())
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"


def test_model_registry_registers_and_promotes_versions() -> None:
    repository.register_model_version(
        "ws_registry",
        "churn",
        "churn_v1",
        "s3://models/churn_v1",
        "sha256_dataset_v1",
        "churn_features_v1",
        {"pr_auc": 0.42, "roc_auc": 0.71, "recall_top_10": 0.55},
    )
    repository.register_model_version(
        "ws_registry",
        "churn",
        "churn_v2",
        "s3://models/churn_v2",
        "sha256_dataset_v2",
        "churn_features_v1",
        {"pr_auc": 0.48, "roc_auc": 0.76, "recall_top_10": 0.58},
    )

    repository.promote_model_version("ws_registry", "churn", "churn_v2")

    versions = repository.list_model_versions("ws_registry", "churn")
    assert {version.version: version.status for version in versions} == {
        "churn_v1": "archived",
        "churn_v2": "production",
    }
    assert repository.get_model_config("ws_registry", "churn")["production_model_version"] == "churn_v2"


def test_model_registry_routes_register_list_and_promote() -> None:
    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "owner_registry"}
    workspace = client.post("/v1/workspaces", headers=admin_headers, json={"name": "Registry SaaS"})
    assert workspace.status_code == 201
    workspace_id = workspace.json()["workspace_id"]
    key_response = client.post(
        f"/v1/workspaces/{workspace_id}/api-keys",
        headers=admin_headers,
        json={"name": "registry"},
    )
    assert key_response.status_code == 201
    api_key = key_response.json()["key"]

    registered = client.post(
        f"/v1/workspaces/{workspace_id}/models/churn/versions",
        headers=admin_headers,
        json={
            "version": "churn_v1",
            "artifact_uri": "s3://models/churn_v1/model.tar.gz",
            "dataset_version": "sha256_dataset_v1",
            "feature_version": "churn_features_v1",
            "metrics": {"pr_auc": 0.42, "roc_auc": 0.71, "recall_top_10": 0.55},
        },
    )
    assert registered.status_code == 201
    assert registered.json()["status"] == "challenger"

    listed = client.get("/v1/models/churn/versions", headers={"X-API-Key": api_key})
    assert listed.status_code == 200
    assert listed.json()[0]["version"] == "churn_v1"

    promoted = client.post(
        f"/v1/workspaces/{workspace_id}/models/churn/versions/churn_v1/promote",
        headers=admin_headers,
    )
    assert promoted.status_code == 200
    assert promoted.json()["status"] == "production"


def test_local_control_plane_creates_workspace_and_scoped_api_key() -> None:
    admin_headers = {"X-Admin-Key": "dev_workspace_key", "X-User-ID": "owner_1"}
    workspace = client.post(
        "/v1/workspaces",
        headers=admin_headers,
        json={"name": "Pilot SaaS"},
    )
    assert workspace.status_code == 201
    workspace_id = workspace.json()["workspace_id"]

    key = client.post(
        f"/v1/workspaces/{workspace_id}/api-keys",
        headers=admin_headers,
        json={"name": "pilot"},
    )
    assert key.status_code == 201
    api_key = key.json()["key"]
    assert api_key.startswith("pk_live_")

    event = client.post(
        "/v1/events",
        headers={"X-API-Key": api_key},
        json={"event_id": "pilot_evt_1", "user_id": "pilot_user", "event": "login"},
    )
    assert event.status_code == 202
    assert client.get("/v1/predict/churn/pilot_user", headers={"X-API-Key": api_key}).status_code == 200

    listed = client.get(f"/v1/workspaces/{workspace_id}/api-keys", headers=admin_headers)
    assert listed.status_code == 200
    key_id = listed.json()[0]["key_id"]
    rotated = client.post(
        f"/v1/workspaces/{workspace_id}/api-keys/{key_id}/rotate",
        headers=admin_headers,
        json={"name": "pilot-rotated"},
    )
    assert rotated.status_code == 201
    assert client.get("/v1/predict/churn/pilot_user", headers={"X-API-Key": api_key}).status_code == 401


def test_auth_endpoints_and_onboarding_bootstrap() -> None:
    class FakeCognito:
        def sign_up(self, email: str, password: str) -> dict[str, object]:
            assert email == "owner@example.com"
            assert password == "Password!12345"
            return {
                "user_sub": "sub_123",
                "confirmed": False,
                "code_delivery": {"Destination": "o***@example.com"},
            }

        def confirm_sign_up(self, email: str, code: str) -> None:
            assert (email, code) == ("owner@example.com", "123456")

        def login(self, email: str, password: str) -> dict[str, object]:
            return {
                "access_token": "access",
                "id_token": "id",
                "refresh_token": "refresh",
                "expires_in": 3600,
                "token_type": "Bearer",
                "challenge": None,
                "session": None,
            }

        def refresh(self, refresh_token: str) -> dict[str, object]:
            assert refresh_token == "refresh"
            return {"access_token": "access-2", "id_token": "id-2", "expires_in": 3600}

        def forgot_password(self, email: str) -> dict[str, object]:
            return {"code_delivery": {"Destination": "o***@example.com"}}

        def confirm_forgot_password(self, email: str, code: str, password: str) -> None:
            assert email == "owner@example.com"

    original_cognito = api_main.cognito_auth
    api_main.cognito_auth = FakeCognito()  # type: ignore[assignment]
    try:
        signup = client.post(
            "/v1/auth/signup",
            json={"email": "owner@example.com", "password": "Password!12345"},
        )
        confirm = client.post(
            "/v1/auth/confirm",
            json={"email": "owner@example.com", "code": "123456"},
        )
        login = client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "Password!12345"},
        )
        refresh = client.post("/v1/auth/refresh", json={"refresh_token": "refresh"})
        forgot = client.post("/v1/auth/forgot-password", json={"email": "owner@example.com"})
        bootstrap = client.post(
            "/v1/onboarding/bootstrap",
            headers={"X-Admin-Key": "dev_workspace_key", "X-User-ID": "sub_123"},
            json={"name": "First workspace"},
        )

        assert signup.status_code == 201
        assert confirm.json()["status"] == "confirmed"
        assert login.json()["access_token"] == "access"
        assert refresh.json()["access_token"] == "access-2"
        assert forgot.json()["status"] == "sent"
        assert bootstrap.status_code == 201
        assert bootstrap.json()["api_key"]["key"].startswith("pk_live_")
    finally:
        api_main.cognito_auth = original_cognito


def test_cognito_client_translates_aws_errors() -> None:
    botocore_exceptions = pytest.importorskip("botocore.exceptions")
    client_error = botocore_exceptions.ClientError

    class FailingCognito:
        def initiate_auth(self, **kwargs: object) -> None:
            raise client_error(
                {"Error": {"Code": "UserNotFoundException", "Message": "User does not exist."}},
                "InitiateAuth",
            )

    cognito = CognitoAuthClient("client-id", "sa-east-1", client=FailingCognito())

    try:
        cognito.login("missing@example.com", "not-a-password")
    except CognitoAuthError as exc:
        assert exc.code == "UserNotFoundException"
        assert str(exc) == "User does not exist."
    else:
        raise AssertionError("expected CognitoAuthError")
