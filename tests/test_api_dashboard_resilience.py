from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from services.api.app import main as api_main
from services.api.app.main import app, repository

client = TestClient(app)


def setup_function() -> None:
    repository.reset()


def test_dashboard_impact_returns_empty_state_when_legacy_schema_is_unavailable(monkeypatch) -> None:
    def fail(_workspace_id: str):
        raise OperationalError("select", {}, Exception("legacy schema"))

    monkeypatch.setattr(api_main.repository, "impact_summary", fail)

    response = client.get("/v1/dashboard/impact", headers={"x-api-key": "dev_workspace_key"})

    assert response.status_code == 200
    assert response.json()["predictions"] == 0
    assert response.json()["mrr_attributed"] == 0.0
