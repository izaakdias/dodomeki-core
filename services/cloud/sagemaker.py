"""Small adapter for the SageMaker Runtime inference contract."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any


class SageMakerInferenceError(RuntimeError):
    """Raised when a SageMaker response cannot be used for a prediction."""


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SageMakerScore:
    score: float
    model_version: str
    reasons: list[dict[str, float | str]]


@dataclass(slots=True)
class SageMakerChurnScorer:
    endpoint_name: str
    region_name: str
    client: Any | None = field(default=None, repr=False)

    def _client_or_create(self) -> Any:
        if self.client is None:
            try:
                import boto3
            except ImportError as exc:  # pragma: no cover - cloud-only path
                raise SageMakerInferenceError("boto3 is required for SageMaker inference") from exc
            self.client = boto3.client("sagemaker-runtime", region_name=self.region_name)
        return self.client

    def score(self, features: dict[str, float | int]) -> SageMakerScore:
        try:
            response = self._client_or_create().invoke_endpoint(
                EndpointName=self.endpoint_name,
                ContentType="application/json",
                Accept="application/json",
                Body=json.dumps({"features": features}, separators=(",", ":")).encode("utf-8"),
            )
            raw_body = response["Body"].read()
            payload = json.loads(raw_body.decode("utf-8") if isinstance(raw_body, bytes) else raw_body)
            score = float(payload["score"])
            if not 0 <= score <= 1:
                raise SageMakerInferenceError("SageMaker score must be between 0 and 1")
            reasons = payload.get("reasons", [])
            if not isinstance(reasons, list):
                raise SageMakerInferenceError("SageMaker reasons must be a list")
            return SageMakerScore(
                score=score,
                model_version=str(payload.get("model_version", self.endpoint_name)),
                reasons=reasons,
            )
        except SageMakerInferenceError:
            raise
        except Exception as exc:
            logger.warning(
                "SageMaker endpoint invocation failed",
                extra={
                    "endpoint": self.endpoint_name,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
                exc_info=True,
            )
            raise SageMakerInferenceError("SageMaker endpoint invocation failed") from exc
