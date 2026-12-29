import pytest
from fastapi.testclient import TestClient

from app.main import app, get_model, get_retriever
from evals.offline import offline_model, search_runbook
from evals.replay import QUEUE_QUESTION


BODY = {"target": "creepoj", "question": QUEUE_QUESTION, "mode": "REPLAY", "caseId": "R01"}


@pytest.mark.parametrize("changes, status, code", [
    ({}, 503, "DEPENDENCY_UNAVAILABLE"),
    ({"caseId": "R99"}, 404, "NOT_FOUND"),
    ({"caseId": "../R01"}, 400, "INVALID_REQUEST"),
    ({"caseId": None}, 400, "INVALID_REQUEST"),
    ({"mode": "LIVE"}, 400, "INVALID_REQUEST"),
    ({"mode": "LIVE", "caseId": None}, 400, "INVALID_REQUEST"),
    ({"windowMinutes": 0}, 400, "INVALID_REQUEST"),
    ({"windowMinutes": 16}, 400, "INVALID_REQUEST"),
    ({"windowMinutes": True}, 400, "INVALID_REQUEST"),
    ({"question": "   "}, 400, "INVALID_REQUEST"),
    ({"question": "a" * 1001}, 400, "INVALID_REQUEST"),
    ({"target": "other"}, 400, "INVALID_REQUEST"),
    ({"url": "private"}, 400, "INVALID_REQUEST"),
])
def test_error_contract(changes, status, code) -> None:
    with TestClient(app) as client:
        response = client.post("/api/diagnoses", json=BODY | changes)
    assert response.status_code == status
    result = response.json()
    assert result["code"] == code and result["data"] is None and result["requestId"]
    assert "private" not in response.text


def test_only_explicit_injection_enables_replay(monkeypatch) -> None:
    monkeypatch.setitem(app.dependency_overrides, get_model, lambda: offline_model)
    monkeypatch.setitem(app.dependency_overrides, get_retriever, lambda: search_runbook)
    with TestClient(app) as client:
        response = client.post("/api/diagnoses", json=BODY)
        assert response.status_code == 200
        reply = response.json()
        assert reply["requestId"] and reply["code"] == "OK"
        data = reply["data"]
        assert data["mode"] == "REPLAY" and data["caseId"] == "R01"
        assert data["status"] == "SUPPORTED" and data["stopReason"] == "FINAL"
        assert data["usage"]["modelCalls"] == 3 and data["usage"]["toolAttempts"] == 2
        assert data["usage"]["inputTokens"] is data["usage"]["outputTokens"] is None
        assert data["observations"][0]["observedAt"] == "2027-01-20T08:00:00Z"
        live = {"target": "creepoj", "question": QUEUE_QUESTION, "mode": "LIVE"}
        unavailable = client.post("/api/diagnoses", json=live)
        assert unavailable.status_code == 503 and unavailable.json()["data"] is None
        assert client.get("/api/status").status_code == 200
