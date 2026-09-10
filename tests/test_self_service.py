import io
import tarfile

from fastapi.testclient import TestClient

from services.api.app import main as api_main
from services.api.app.code_discovery import CodeDiscoveryFinding, CodeDiscoveryResult, scan_archive
from services.api.app.main import app, repository

client = TestClient(app)
HEADERS = {"x-api-key": "dev_workspace_key"}


def setup_function() -> None:
    repository.reset()


def test_module_catalog_toggle_and_activation_metrics() -> None:
    modules = client.get("/v1/modules", headers=HEADERS)
    assert modules.status_code == 200
    by_key = {item["key"]: item for item in modules.json()}
    assert by_key["churn"]["enabled"] is True
    assert by_key["ranking"]["availability"] == "locked"

    enabled = client.put("/v1/modules/conversion", headers=HEADERS, json={"enabled": True})
    locked = client.put("/v1/modules/ranking", headers=HEADERS, json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True
    assert locked.status_code == 409

    event = client.post("/v1/events", headers=HEADERS, json={"event_id": "activation_evt", "user_id": "u1", "event": "login"})
    prediction = client.get("/v1/predict/churn/u1", headers=HEADERS)
    activation = client.get("/v1/activation", headers=HEADERS)
    assert event.status_code == 202
    assert prediction.status_code == 200
    assert activation.status_code == 200
    assert activation.json()["events_count"] == 1
    assert activation.json()["predictions_count"] == 1
    assert activation.json()["coverage_pct"] == 100.0
    assert activation.json()["activated"] is True
    assert activation.json()["positive_outcomes"] == 0
    assert activation.json()["negative_outcomes"] == 0
    assert activation.json()["training_progress_pct"] == 0.0
    assert activation.json()["training_ready"] is False


def test_model_catalog_reflects_enabled_modules_and_runtime_modes() -> None:
    initial = client.get("/v1/models", headers=HEADERS)
    assert initial.status_code == 200
    assert initial.json() == [{"name": "churn", "version": "churn_baseline_v0", "status": "baseline", "trained_at": None}]

    enabled = client.put("/v1/modules/conversion", headers=HEADERS, json={"enabled": True})
    assert enabled.status_code == 200

    models = client.get("/v1/models", headers=HEADERS)
    assert models.status_code == 200
    assert models.json() == [
        {"name": "churn", "version": "churn_baseline_v0", "status": "baseline", "trained_at": None},
        {"name": "conversion", "version": "conversion_baseline_v0", "status": "baseline", "trained_at": None},
    ]


def test_code_discovery_is_relative_and_read_only() -> None:
    archive_buffer = io.BytesIO()
    with tarfile.open(fileobj=archive_buffer, mode="w:gz") as archive:
        source = b'track("subscription_cancelled", { userId });\ntrack("payment_succeeded");\n'
        directory = tarfile.TarInfo("acme-product")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        file_info = tarfile.TarInfo("acme-product/src/events.ts")
        file_info.size = len(source)
        archive.addfile(file_info, io.BytesIO(source))

    result = scan_archive(archive_buffer.getvalue(), ["src"])
    assert result.files_scanned == 1
    assert {finding.event_name for finding in result.findings} == {"subscription_cancelled", "payment_succeeded"}
    assert all(finding.file_path == "src/events.ts" for finding in result.findings)
    assert all("track(" not in finding.evidence for finding in result.findings)


def test_code_connection_scan_and_approval_maps_event(monkeypatch) -> None:
    missing_consent = client.post(
        "/v1/code-connections",
        headers=HEADERS,
        json={"repository_url": "https://github.com/acme/product"},
    )
    assert missing_consent.status_code == 422

    connection = client.post(
        "/v1/code-connections",
        headers=HEADERS,
        json={"repository_url": "https://github.com/acme/product", "read_only_consent": True},
    )
    assert connection.status_code == 201
    connection_id = connection.json()["connection_id"]
    monkeypatch.setattr(
        api_main,
        "scan_github_repository",
        lambda *_args: CodeDiscoveryResult(
            files_scanned=3,
            findings=[
                CodeDiscoveryFinding(
                    event_name="subscription_cancelled",
                    category="churn",
                    file_path="src/events.ts",
                    line_number=12,
                    language="typescript",
                    confidence=0.93,
                    evidence="instrumentation call",
                    suggested_modules=["churn", "event_discovery"],
                )
            ],
        ),
    )
    scan = client.post(
        "/v1/code-scans",
        headers=HEADERS,
        json={"connection_id": connection_id, "access_token": "token-that-is-never-persisted-123"},
    )
    assert scan.status_code == 201
    scan_id = scan.json()["scan_id"]
    findings = client.get(f"/v1/code-scans/{scan_id}/findings", headers=HEADERS)
    assert findings.status_code == 200
    finding_id = findings.json()[0]["finding_id"]

    approval = client.post(
        f"/v1/code-scans/{scan_id}/findings/{finding_id}/approve",
        headers=HEADERS,
        json={"module_key": "churn"},
    )
    config = client.get("/v1/models/churn/config", headers=HEADERS)
    connections = client.get("/v1/code-connections", headers=HEADERS)
    assert approval.status_code == 200
    assert approval.json()["approved"] is True
    assert config.json()["positive_event"] == "subscription_cancelled"
    assert connections.json()[0]["token_configured"] is False
