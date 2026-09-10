from fastapi.testclient import TestClient

from services.api.app.main import app, repository

client = TestClient(app)
HEADERS = {"x-api-key": "dev_workspace_key"}


def setup_function() -> None:
    repository.reset()


def _examples() -> list[dict[str, object]]:
    return [
        {
            "profile": {"city": "SP", "interests": ["ai", "music"]},
            "candidate": {"city": "SP", "interests": ["ai", "music"]},
            "label": 1,
        },
        {
            "profile": {"city": "SP", "interests": ["ai"]},
            "candidate": {"city": "RJ", "interests": ["surf"]},
            "label": 0,
        },
        {
            "profile": {"city": "RJ", "interests": ["design"]},
            "candidate": {"city": "RJ", "interests": ["design", "music"]},
            "label": 1,
        },
        {
            "profile": {"city": "BH", "interests": ["finance"]},
            "candidate": {"city": "POA", "interests": ["sports"]},
            "label": 0,
        },
    ]


def test_match_baseline_and_trained_model_are_explainable() -> None:
    baseline = client.post(
        "/v1/match",
        headers=HEADERS,
        json={
            "profile": {"city": "SP", "interests": ["ai"]},
            "candidates": [
                {"candidate_id": "far", "profile": {"city": "RJ", "interests": ["surf"]}},
                {"candidate_id": "near", "profile": {"city": "SP", "interests": ["ai"]}},
            ],
        },
    )
    trained = client.post(
        "/v1/match/train",
        headers=HEADERS,
        json={"model_name": "people-v1", "examples": _examples()},
    )
    match = client.post(
        "/v1/match",
        headers=HEADERS,
        json={
            "model_name": "people-v1",
            "request_id": "match_1",
            "profile": {"city": "SP", "interests": ["ai", "music"]},
            "candidates": [
                {"candidate_id": "far", "profile": {"city": "RJ", "interests": ["surf"]}},
                {"candidate_id": "near", "profile": {"city": "SP", "interests": ["ai", "music"]}},
            ],
        },
    )
    models = client.get("/v1/match/models", headers=HEADERS)

    assert baseline.status_code == 200
    assert baseline.json()["mode"] == "baseline"
    assert baseline.json()["results"][0]["candidate_id"] == "near"
    assert trained.status_code == 201
    assert trained.json()["training_examples"] == 4
    assert match.status_code == 200
    assert match.json()["mode"] == "trained"
    assert match.json()["results"][0]["candidate_id"] == "near"
    assert match.json()["results"][0]["reasons"]
    assert models.status_code == 200
    assert models.json()[0]["model_name"] == "people-v1"


def test_match_feedback_requires_a_candidate_from_the_request() -> None:
    response = client.post(
        "/v1/match",
        headers=HEADERS,
        json={
            "request_id": "feedback-request",
            "profile": {"city": "SP"},
            "candidates": [{"candidate_id": "candidate-1", "profile": {"city": "SP"}}],
        },
    )
    feedback = client.post(
        "/v1/match/feedback",
        headers=HEADERS,
        json={"request_id": "feedback-request", "candidate_id": "candidate-1", "outcome": 1},
    )
    invalid = client.post(
        "/v1/match/feedback",
        headers=HEADERS,
        json={"request_id": "feedback-request", "candidate_id": "missing", "outcome": 1},
    )

    assert response.status_code == 200
    assert feedback.status_code == 202
    assert invalid.status_code == 422


def test_match_training_requires_both_classes_and_rejects_pii() -> None:
    one_class = client.post(
        "/v1/match/train",
        headers=HEADERS,
        json={
            "examples": [
                {"profile": {"city": "SP"}, "candidate": {"city": "SP"}, "label": 1},
                {"profile": {"city": "RJ"}, "candidate": {"city": "RJ"}, "label": 1},
                {"profile": {"city": "BH"}, "candidate": {"city": "BH"}, "label": 1},
                {"profile": {"city": "POA"}, "candidate": {"city": "POA"}, "label": 1},
            ],
        },
    )
    pii = client.post(
        "/v1/match",
        headers=HEADERS,
        json={
            "profile": {"email": "person@example.com"},
            "candidates": [{"candidate_id": "candidate-1", "profile": {"city": "SP"}}],
        },
    )

    assert one_class.status_code == 422
    assert pii.status_code == 422
