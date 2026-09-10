#!/usr/bin/env python3
"""Run an API smoke test against the isolated mock workspace database."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from services.api.app.main import app

API_KEY = "dev_workspace_key"
USER_HIGH = "mock_user_001"
USER_LOW = "mock_user_047"


def main() -> None:
    headers = {"x-api-key": API_KEY}
    checks: dict[str, Any] = {}

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200, health.text
        checks["health"] = health.json()

        ready = client.get("/ready")
        assert ready.status_code == 200, ready.text
        assert ready.json()["status"] == "ready", ready.text
        checks["ready"] = ready.json()

        modules = client.get("/v1/modules", headers=headers)
        assert modules.status_code == 200, modules.text
        module_payload = modules.json()
        enabled = {item["key"] for item in module_payload if item["enabled"]}
        expected_enabled = {"churn", "event_discovery", "conversion", "ltv", "actions", "anomalies"}
        assert expected_enabled.issubset(enabled), module_payload
        assert "ranking" in {item["key"] for item in module_payload}, module_payload
        checks["modules"] = {
            "count": len(module_payload),
            "enabled": sorted(enabled),
            "locked": [item["key"] for item in module_payload if item["availability"] == "locked"],
        }

        activation = client.get("/v1/activation", headers=headers)
        assert activation.status_code == 200, activation.text
        activation_payload = activation.json()
        assert activation_payload["activated"] is True, activation_payload
        assert activation_payload["identified_users"] == 48, activation_payload
        assert activation_payload["predicted_users"] == 48, activation_payload
        assert activation_payload["coverage_pct"] == 100.0, activation_payload
        checks["activation"] = activation_payload

        dashboard = client.get("/v1/dashboard/summary", headers=headers)
        assert dashboard.status_code == 200, dashboard.text
        dashboard_payload = dashboard.json()
        assert dashboard_payload["users_analyzed"] == 48, dashboard_payload
        assert dashboard_payload["high_risk"] == 16, dashboard_payload
        assert dashboard_payload["medium_risk"] == 16, dashboard_payload
        assert dashboard_payload["low_risk"] == 16, dashboard_payload
        checks["dashboard"] = dashboard_payload

        impact = client.get("/v1/dashboard/impact", headers=headers)
        assert impact.status_code == 200, impact.text
        impact_payload = impact.json()
        assert impact_payload["predictions"] == 48, impact_payload
        assert impact_payload["labeled_predictions"] == 48, impact_payload
        assert impact_payload["outcomes"] == 48, impact_payload
        assert impact_payload["lift"] > 1.0, impact_payload
        checks["impact"] = impact_payload

        configs: dict[str, Any] = {}
        for model_name in ("churn", "conversion", "actions", "ltv", "anomalies"):
            response = client.get(f"/v1/models/{model_name}/config", headers=headers)
            assert response.status_code == 200, response.text
            configs[model_name] = response.json()
        assert configs["churn"]["positive_event"] == "subscription_cancelled", configs
        assert configs["conversion"]["positive_event"] == "subscription_started", configs
        assert configs["ltv"]["revenue_property"] == "mrr", configs
        assert configs["actions"]["execution_mode"] == "recommendation", configs
        assert configs["anomalies"]["minimum_cohort_size"] == 20, configs
        checks["configs"] = configs

        connections = client.get("/v1/code-connections", headers=headers)
        assert connections.status_code == 200, connections.text
        assert len(connections.json()) == 1, connections.text
        scans = client.get("/v1/code-scans", headers=headers)
        assert scans.status_code == 200, scans.text
        scan_payload = scans.json()
        assert len(scan_payload) == 1 and scan_payload[0]["status"] == "indexed", scan_payload
        scan_id = scan_payload[0]["scan_id"]
        findings = client.get(f"/v1/code-scans/{scan_id}/findings", headers=headers)
        assert findings.status_code == 200, findings.text
        finding_payload = findings.json()
        assert len(finding_payload) == 3, finding_payload
        assert all(item["approved"] for item in finding_payload), finding_payload
        checks["code_discovery"] = {
            "connections": len(connections.json()),
            "scans": len(scan_payload),
            "findings": len(finding_payload),
            "approved": sum(1 for item in finding_payload if item["approved"]),
        }

        churn = client.get(f"/v1/predict/churn/{USER_HIGH}", headers=headers)
        assert churn.status_code == 200, churn.text
        churn_payload = churn.json()
        assert churn_payload["risk"] == "high", churn_payload
        assert 0.0 <= churn_payload["score"] <= 1.0, churn_payload

        conversion = client.get(f"/v1/predict/conversion/{USER_LOW}", headers=headers)
        assert conversion.status_code == 200, conversion.text
        conversion_payload = conversion.json()
        assert 0.0 <= conversion_payload["score"] <= 1.0, conversion_payload

        ltv = client.get(f"/v1/predict/ltv/{USER_LOW}", headers=headers)
        assert ltv.status_code == 200, ltv.text
        ltv_payload = ltv.json()
        assert ltv_payload["predicted_ltv"] > 0, ltv_payload
        assert ltv_payload["currency"] == "BRL", ltv_payload

        action = client.get(f"/v1/next-best-action/{USER_HIGH}", headers=headers)
        assert action.status_code == 200, action.text
        action_payload = action.json()
        assert action_payload["action"], action_payload

        anomalies = client.get(f"/v1/anomalies/{USER_HIGH}", headers=headers)
        assert anomalies.status_code == 200, anomalies.text
        anomaly_payload = anomalies.json()
        assert anomaly_payload["status"] in {"normal", "anomalous"}, anomaly_payload

        smoke_event = client.post(
            "/v1/events",
            headers={**headers, "Idempotency-Key": "mock-api-smoke-001"},
            json={
                "event_id": "mock-api-smoke-event-001",
                "user_id": USER_LOW,
                "event": "feature_used",
                "timestamp": datetime.now(UTC).isoformat(),
                "properties": {"feature": "smoke_test"},
            },
        )
        assert smoke_event.status_code == 202, smoke_event.text
        assert smoke_event.json()["status"] in {"accepted", "duplicate"}, smoke_event.text

        usage = client.get("/v1/usage", headers=headers)
        assert usage.status_code == 200, usage.text
        usage_payload = usage.json()
        assert usage_payload["events"] >= 336, usage_payload
        assert usage_payload["predictions"] >= 48, usage_payload
        checks["api_flow"] = {
            "churn": {"risk": churn_payload["risk"], "score": churn_payload["score"]},
            "conversion": {"intent": conversion_payload["intent"], "score": conversion_payload["score"]},
            "ltv": {"predicted_ltv": ltv_payload["predicted_ltv"], "currency": ltv_payload["currency"]},
            "next_best_action": action_payload["action"],
            "anomalies": anomaly_payload["status"],
            "event_ingestion": smoke_event.json()["status"],
            "usage": usage_payload,
        }

    print(json.dumps({"status": "passed", "checks": checks}, indent=2, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
