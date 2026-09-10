"""Small, typed-enough Python client with retries and idempotent event calls."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Self

import httpx

DEFAULT_API_BASE_URL = "http://localhost:8000"


class PredictiveAPIError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class PredictiveClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_API_BASE_URL,
        timeout: float = 10.0,
        max_retries: int = 3,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self._client = http_client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def track(
        self,
        *,
        user_id: str,
        event: str,
        event_id: str | None = None,
        timestamp: str | datetime | None = None,
        properties: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = {
            "event_id": event_id,
            "user_id": user_id,
            "event": event,
            "timestamp": timestamp.isoformat() if isinstance(timestamp, datetime) else timestamp,
            "properties": properties or {},
        }
        return self._request("POST", "/v1/events", body=body, idempotency_key=event_id)

    def track_batch(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        return self._request("POST", "/v1/events/batch", body={"events": events})

    def identify(self, *, user_id: str, traits: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("POST", "/v1/identify", body={"user_id": user_id, "traits": traits or {}})

    def predict_churn(self, user_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/predict/churn/{user_id}")

    def predict_conversion(self, user_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/predict/conversion/{user_id}")

    def predict_ltv(self, user_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/predict/ltv/{user_id}")

    def next_best_action(self, user_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/next-best-action/{user_id}")

    def anomalies(self, user_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/anomalies/{user_id}")

    def outcome(
        self,
        *,
        user_id: str,
        outcome: str,
        prediction_id: str | None = None,
        timestamp: str | datetime | None = None,
        value: Any = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/outcomes",
            body={
                "user_id": user_id,
                "outcome": outcome,
                "prediction_id": prediction_id,
                "timestamp": timestamp.isoformat() if isinstance(timestamp, datetime) else timestamp,
                "value": value,
            },
        )

    def rank(
        self,
        *,
        candidates: list[dict[str, Any]],
        context: dict[str, Any] | None = None,
        request_id: str | None = None,
        limit: int = 50,
        exploration_epsilon: float = 0.0,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/rank",
            body={
                "request_id": request_id,
                "context": context or {},
                "candidates": candidates,
                "limit": limit,
                "exploration_epsilon": exploration_epsilon,
            },
        )

    def train_match(
        self,
        *,
        examples: list[dict[str, Any]],
        model_name: str = "default",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/match/train",
            body={"model_name": model_name, "examples": examples},
        )

    def match(
        self,
        *,
        profile: dict[str, Any],
        candidates: list[dict[str, Any]],
        model_name: str = "default",
        request_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/match",
            body={
                "model_name": model_name,
                "request_id": request_id,
                "profile": profile,
                "candidates": candidates,
                "limit": limit,
            },
        )

    def match_feedback(
        self,
        *,
        request_id: str,
        candidate_id: str,
        outcome: float,
        value: Any = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/match/feedback",
            body={
                "request_id": request_id,
                "candidate_id": candidate_id,
                "outcome": outcome,
                "value": value,
            },
        )

    def match_models(self) -> dict[str, Any]:
        return self._request("GET", "/v1/match/models")

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        headers = {"content-type": "application/json", "x-api-key": self.api_key}
        if idempotency_key:
            headers["idempotency-key"] = idempotency_key
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=body,
                    timeout=self.timeout,
                )
            except httpx.RequestError:
                if attempt == self.max_retries:
                    raise
            else:
                payload = response.json() if response.content else {}
                if response.is_success:
                    return payload
                if response.status_code not in {408, 425, 429} and response.status_code < 500:
                    raise PredictiveAPIError(response.status_code, payload.get("detail", "Predictive API request failed"))
                if attempt == self.max_retries:
                    raise PredictiveAPIError(response.status_code, payload.get("detail", "Predictive API request failed"))
            time.sleep(min(1.0 * 2**attempt, 8.0))
        raise RuntimeError("Predictive request exhausted retries")
