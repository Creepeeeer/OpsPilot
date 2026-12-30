import pytest
from fastapi.testclient import TestClient

from app.knowledge.search import Search, combine
from app.knowledge.store import Knowledge
from app.main import create_app


@pytest.mark.parametrize("change", [{"query":" "},{"topK":0},{"topK":11},{"strategy":"x"},
                                     {"rerank":True},{"topK":True},{"model":"other"}])
def test_invalid_search(change):
    app = create_app()
    app.state.knowledge = Knowledge(None)
    with TestClient(app) as client:
        res = client.post("/api/retrieval/search", json={"query":"ok"} | change)
        assert res.status_code == 400 and res.json()["code"] == "INVALID_REQUEST"


def test_empty():
    assert combine(Search(query="x"), [], []) == []
