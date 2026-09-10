import json
from datetime import UTC, datetime
from typing import Self
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient

from services.api.app import main as api_main
from services.api.app.main import app, repository
from services.integrations import (
    AdapterError,
    AdapterEvent,
    GenericWebhookAdapter,
    HimetricaAdapter,
    HubSpotAdapter,
    PostHogAdapter,
    SegmentAdapter,
    SentryAdapter,
    StripeAdapter,
    SyncResult,
)
from services.integrations import adapters as adapter_module

client = TestClient(app)
HEADERS = {"x-api-key": "dev_workspace_key"}


def setup_function() -> None:
    repository.reset()


class FakeResponse:
    def __init__(self, payload: object, headers: dict[str, str] | None = None) -> None:
        self.payload = json.dumps(payload).encode("utf-8")
        self.headers = headers or {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


def test_sentry_adapter_imports_only_user_linked_events(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = [
        FakeResponse([{"slug": "billing", "name": "Billing"}]),
        FakeResponse(
            [
                {
                    "eventID": "evt-1",
                    "dateCreated": "2026-08-18T12:00:00Z",
                    "user": {"id": "user-123"},
                    "title": "Checkout failed",
                    "level": "error",
                    "groupID": "group-1",
                    "tags": [{"key": "environment", "value": "production"}],
                },
                {"eventID": "evt-2", "dateCreated": "2026-08-18T12:01:00Z", "user": None},
            ],
            headers={"Link": '<https://sentry.io/next?cursor=next>; rel="next"; results="true"'},
        ),
    ]

    def fake_urlopen(_request: object, *, timeout: int) -> FakeResponse:
        assert timeout == 15
        return responses.pop(0)

    monkeypatch.setattr(adapter_module, "urlopen", fake_urlopen)

    result = SentryAdapter(
        {"organization_slug": "acme", "project_slug": "billing", "lookback_days": 7}
    ).pull_events("sentry-token")

    assert len(result.events) == 1
    assert result.skipped == 1
    assert result.next_cursor == "next"
    assert result.events[0].event_id == "sentry_evt-1"
    assert result.events[0].user_id == "sentry:user-123"
    assert result.events[0].timestamp.tzinfo is UTC
    assert result.events[0].properties["sentry_environment"] == "production"


def test_sentry_adapter_requires_a_project() -> None:
    with pytest.raises(AdapterError, match="project_slug"):
        SentryAdapter({"organization_slug": "acme"})


def test_himetrica_adapter_accepts_missing_healthcheck_visitor(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(_request: object, *, timeout: int) -> None:
        del timeout
        raise HTTPError("https://app.himetrica.com/api/v1/user-id", 404, "not found", {}, None)

    monkeypatch.setattr(adapter_module, "urlopen", fake_urlopen)

    detail = HimetricaAdapter({}).test_connection("hm_sk_test_secret")

    assert "autenticada" in detail


def test_himetrica_adapter_sends_canonical_event(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[object] = []

    def fake_urlopen(request: object, *, timeout: int) -> FakeResponse:
        del timeout
        requests.append(request)
        return FakeResponse({"success": True})

    monkeypatch.setattr(adapter_module, "urlopen", fake_urlopen)
    adapter = HimetricaAdapter({})
    event = adapter_module.AdapterEvent(
        event_id="evt-1",
        user_id="user-1",
        event="feature_used",
        timestamp=datetime(2026, 8, 18, tzinfo=UTC),
        properties={"feature": "reports"},
    )

    assert adapter.push_events([event], "hm_sk_test_secret") == 1
    request = requests[0]
    body = json.loads(request.data.decode("utf-8"))
    assert request.headers["X-api-key"] == "hm_sk_test_secret"
    assert body["userId"] == "user-1"
    assert body["eventName"] == "feature_used"
    assert body["properties"]["source"] == "dodomeki"


def test_sentry_integration_can_test_and_import(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SentryAdapter, "test_connection", lambda _self, _secret: "ok")
    monkeypatch.setattr(
        SentryAdapter,
        "pull_events",
        lambda _self, _secret, *, cursor=None, limit=100: SyncResult(
            events=[AdapterEvent("sentry_evt-1", "sentry:user-1", "sentry_error", datetime(2026, 8, 18, tzinfo=UTC), {})],
            skipped=2,
            next_cursor="next",
            detail="ok",
        ),
    )
    created = client.post(
        "/v1/integrations",
        headers=HEADERS,
        json={
            "provider": "sentry",
            "name": "sentry-readonly",
            "config": {"organization_slug": "acme", "project_slug": "billing"},
            "secret": "sentry-secret-123",
        },
    )

    assert created.status_code == 201
    integration_id = created.json()["integration_id"]
    tested = client.post(
        f"/v1/integrations/{integration_id}/test",
        headers=HEADERS,
        json={"secret": "sentry-secret-123"},
    )
    synced = client.post(
        f"/v1/integrations/{integration_id}/sync",
        headers=HEADERS,
        json={"secret": "sentry-secret-123"},
    )

    assert tested.status_code == 200
    assert tested.json()["status"] == "ready"
    assert synced.status_code == 200
    assert synced.json()["imported"] == 1
    assert synced.json()["skipped"] == 2
    assert repository.event_by_id("workspace_dev", "sentry_evt-1") is not None


def test_himetrica_integration_is_a_dispatch_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(HimetricaAdapter, "test_connection", lambda _self, _secret: "ok")
    monkeypatch.setattr(HimetricaAdapter, "push_events", lambda _self, events, _secret: len(events))
    created = client.post(
        "/v1/integrations",
        headers=HEADERS,
        json={"provider": "himetrica", "name": "himetrica-bridge", "config": {}, "secret": "hm_sk_test_secret"},
    )
    assert created.status_code == 201
    integration_id = created.json()["integration_id"]
    dispatched = client.post(
        f"/v1/integrations/{integration_id}/dispatch",
        headers=HEADERS,
        json={
            "secret": "hm_sk_test_secret",
            "events": [{"event_id": "evt-bridge", "user_id": "user-1", "event": "login"}],
        },
    )
    assert dispatched.status_code == 200
    assert dispatched.json()["dispatched"] == 1


@pytest.mark.parametrize(
    ("adapter_type", "config", "secret", "expected_path"),
    [
        (PostHogAdapter, {}, "ph_project_test", "/batch/"),
        (SegmentAdapter, {}, "segment_write_key", "/v1/batch"),
        (GenericWebhookAdapter, {"url": "https://customer.test/events"}, "shared-secret", "/events"),
    ],
)
def test_destination_adapters_translate_canonical_events(
    monkeypatch: pytest.MonkeyPatch,
    adapter_type: type,
    config: dict[str, str],
    secret: str,
    expected_path: str,
) -> None:
    requests: list[object] = []

    def fake_urlopen(request: object, *, timeout: int) -> FakeResponse:
        del timeout
        requests.append(request)
        return FakeResponse({"ok": True})

    monkeypatch.setattr(adapter_module, "urlopen", fake_urlopen)
    event = AdapterEvent(
        event_id="evt-destination-1",
        user_id="user-1",
        event="feature_used",
        timestamp=datetime(2026, 8, 18, tzinfo=UTC),
        properties={"feature": "reports"},
    )

    assert adapter_type(config).push_events([event], secret) == 1
    request = requests[0]
    assert expected_path in request.full_url
    body = json.loads(request.data.decode("utf-8"))
    if adapter_type is PostHogAdapter:
        assert body["api_key"] == secret
        assert body["batch"][0]["distinct_id"] == "user-1"
    elif adapter_type is SegmentAdapter:
        assert body["batch"][0]["messageId"] == "evt-destination-1"
        assert request.headers["Authorization"].startswith("Basic ")
    else:
        assert body["events"][0]["event_id"] == "evt-destination-1"
        assert request.headers["X-dodomeki-signature"].startswith("sha256=")


def test_hubspot_adapter_imports_paged_occurrences(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: object, *, timeout: int) -> FakeResponse:
        del timeout
        assert "eventType=pe123_feature_used" in request.full_url
        return FakeResponse(
            {
                "results": [
                    {
                        "id": "hs-event-1",
                        "eventType": "pe123_feature_used",
                        "objectId": "user-1",
                        "occurredAt": "2026-08-18T12:00:00Z",
                        "properties": {"feature": "reports"},
                    }
                ],
                "paging": {"next": {"after": "next-page"}},
            }
        )

    monkeypatch.setattr(adapter_module, "urlopen", fake_urlopen)
    result = HubSpotAdapter({"event_name": "pe123_feature_used"}).pull_events("hubspot-token")

    assert result.next_cursor == "next-page"
    assert result.events[0].event_id == "hubspot_hs-event-1"
    assert result.events[0].user_id == "user-1"
    assert result.events[0].properties["feature"] == "reports"


def test_stripe_adapter_imports_only_events_with_configured_user_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(_request: object, *, timeout: int) -> FakeResponse:
        del timeout
        return FakeResponse(
            {
                "has_more": True,
                "data": [
                    {
                        "id": "evt-stripe-1",
                        "type": "invoice.paid",
                        "created": 1_755_523_200,
                        "data": {"object": {"id": "in_1", "amount_paid": 9900, "currency": "brl", "metadata": {"user_id": "user-1"}}},
                    },
                    {
                        "id": "evt-stripe-2",
                        "type": "invoice.paid",
                        "created": 1_755_523_201,
                        "data": {"object": {"id": "in_2", "metadata": {}}},
                    },
                ],
            }
        )

    monkeypatch.setattr(adapter_module, "urlopen", fake_urlopen)
    result = StripeAdapter({}).pull_events("sk_test_secret", limit=2)

    assert result.next_cursor == "evt-stripe-2"
    assert result.skipped == 1
    assert result.events[0].event == "stripe.invoice.paid"
    assert result.events[0].properties["amount_paid"] == 9900


def test_integration_webhook_normalizes_and_deduplicates_generic_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "webhook-secret"
    monkeypatch.setattr(api_main, "_integration_secret", lambda _record, _override=None: secret)
    created = client.post(
        "/v1/integrations",
        headers=HEADERS,
        json={
            "provider": "generic_webhook",
            "name": "generic-inbound",
            "config": {"url": "https://customer.test/events"},
            "secret": secret,
        },
    )
    assert created.status_code == 201
    integration_id = created.json()["integration_id"]
    body = json.dumps(
        {"events": [{"event_id": "external-1", "user_id": "user-1", "event": "login"}]}
    ).encode("utf-8")
    digest = __import__("hmac").new(secret.encode(), body, __import__("hashlib").sha256).hexdigest()
    headers = {**HEADERS, "X-Dodomeki-Signature": f"sha256={digest}"}

    first = client.post(f"/v1/integrations/{integration_id}/webhook", headers=headers, content=body)
    second = client.post(f"/v1/integrations/{integration_id}/webhook", headers=headers, content=body)

    assert first.status_code == 200
    assert first.json()["status"] == "accepted"
    assert first.json()["imported"] == 1
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
