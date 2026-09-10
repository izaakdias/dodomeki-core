import httpx
from predictive_sdk import PredictiveClient


def test_python_sdk_sends_idempotency_and_parity_contract() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "accepted"})

    transport = httpx.MockTransport(handler)
    with PredictiveClient(
        "pk_test",
        base_url="https://example.test",
        http_client=httpx.Client(transport=transport),
    ) as client:
        result = client.track(user_id="u1", event="login", event_id="evt_1")

    assert result["status"] == "accepted"
    assert calls[0].headers["x-api-key"] == "pk_test"
    assert calls[0].headers["idempotency-key"] == "evt_1"
