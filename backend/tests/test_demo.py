import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from evals.demo import create_demo
from evals.offline import QUEUE_QUESTION
from tests.server import serve

BODY = {"mode": "REPLAY", "caseId": "R01", "target": "creepoj", "question": QUEUE_QUESTION}
URL = "/api/diagnoses"


def test_instances_are_isolated():
    with TestClient(app) as normal, TestClient(create_demo()) as demo:
        assert normal.get("/api/demo").status_code == 404
        cases = demo.get("/api/demo").json()["data"]["cases"]
        assert len(cases) == 8 and all(set(c) == {"caseId", "question"} for c in cases)
        assert {c["question"] for c in cases[:6]} == {QUEUE_QUESTION}
        ids = set()
        for _ in range(2):
            assert normal.post(URL + "?demo=1", headers={"X-Demo": "true"}, json=BODY).status_code == 503
            reply = demo.post(URL, json=BODY).json()
            ids.add(reply["requestId"])
            assert reply["data"]["usage"]["toolAttempts"] == 2
        assert len(ids) == 2
        for change, code in [({"caseId": "R99"}, 404), ({"mode": "OTHER"}, 400),
                             ({"caseId": "../R01"}, 400), ({"question": "天气如何"}, 400)]:
            assert demo.post(URL, json=BODY | change).status_code == code
        assert demo.post(URL, json={"mode": "LIVE", "target": "creepoj", "question": QUEUE_QUESTION}).status_code == 503


@pytest.mark.anyio
async def test_real_http_demo():
    async with serve(create_demo()) as address, httpx.AsyncClient(base_url=address, trust_env=False) as client:
        for case, expected, calls in [("R01", "SUPPORTED", 2), ("R02", "SUPPORTED", 3),
                                      ("R03", "INSUFFICIENT", 1)]:
            res = await client.post(URL, json=BODY | {"caseId": case})
            assert res.status_code == 200
            data = res.json()["data"]
            tools = [o["tool"] for o in data["observations"]]
            print(case, data["status"], data["evidenceIds"], tools, data["unknowns"])
            assert data["status"] == expected and len(tools) == calls
            assert data["unknowns"] and data["caseId"] == case
        assert data["observations"][0]["status"] == "TIMEOUT"
        assert "consumers=0" not in res.text
