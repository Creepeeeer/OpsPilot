from fastapi.testclient import TestClient

from app.main import app


def test_status_contract_and_request_id() -> None:
    with TestClient(app) as client:
        ids = []
        for _ in range(2):
            response = client.get("/api/status")
            assert response.status_code == 200
            body = response.json()
            request_id = body["requestId"]
            assert isinstance(request_id, str) and request_id.strip()
            assert body == {
                "code": "OK",
                "message": "ok",
                "requestId": request_id,
                "data": {"service": "opspilot", "status": "UP"},
            }
            ids.append(request_id)
        assert ids[0] != ids[1]


def test_unknown_route() -> None:
    with TestClient(app) as client:
        assert client.get("/api/missing").status_code == 404
