from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.diagnosis.workflow import DependencyUnavailable
from app.main import get_model, get_retriever
from evals.demo import create_demo
from evals.offline import offline_model
from tests.server import serve
from tests.test_demo import BODY, URL
from tests.test_stream import STREAM, parse


@pytest.mark.parametrize("path", [URL, STREAM])
@pytest.mark.parametrize("dep,error", [(get_retriever, OSError), (get_model, DependencyUnavailable),
                                       (get_model, TypeError)])
def test_failure_classification(path, dep, error):
    demo = create_demo()
    fail = AsyncMock(side_effect=error("PRIVATE_KEY"))
    demo.dependency_overrides[dep] = lambda: fail
    with TestClient(demo, raise_server_exceptions=False) as client:
        response = client.post(path, json=BODY)
    fail.assert_awaited_once()
    assert "PRIVATE_KEY" not in response.text and BODY["question"] not in response.text
    if path == URL and error is TypeError:
        assert response.status_code == 500
        return
    assert response.headers["cache-control"] == "no-store"
    if path == URL:
        assert response.status_code == 503
        data = response.json()
    else:
        name, data = parse(response)[-1]
        assert name == "error" and response.status_code == 200
    assert data["code"] == ("INTERNAL_ERROR" if error is TypeError else "DEPENDENCY_UNAVAILABLE")
    assert data["requestId"] and data["data"] is None


@pytest.mark.parametrize("path", [URL, STREAM])
@pytest.mark.parametrize("case", ["R01", "R03"])
def test_keep_partial_and_tool_timeout(path, case):
    demo = create_demo()

    async def partial(inputs):
        if inputs.messages:
            raise DependencyUnavailable
        return await offline_model(inputs)

    model = AsyncMock(wraps=partial if case == "R01" else offline_model)
    demo.dependency_overrides[get_model] = lambda: model
    with TestClient(demo) as client:
        for change, code in [({"caseId": "R99"}, 404), ({"windowMinutes": 0}, 400)]:
            error = client.post(path, json=BODY | change)
            assert error.status_code == code and error.headers["cache-control"] == "no-store"
        response = client.post(path, json=BODY | {"caseId": case})
    assert response.headers["cache-control"] == "no-store" and response.status_code == 200
    data = (response.json() if path == URL else parse(response)[-1][1])["data"]
    assert data["status"] == "INSUFFICIENT" and data["stopReason"] == "MISSING_EVIDENCE"
    assert data["evidenceIds"] == (["T1"] if case == "R01" else [])
    assert data["observations"][0]["status"] == ("OK" if case == "R01" else "TIMEOUT")
    assert model.await_count == 2


@pytest.mark.anyio
async def test_real_http_for_both_paths():
    demo = create_demo()
    async with serve(demo) as address, httpx.AsyncClient(base_url=address, trust_env=False) as client:
        for fails in (False, True):
            if fails:
                demo.dependency_overrides[get_model] = lambda: AsyncMock(side_effect=DependencyUnavailable)
            sync = await client.post(URL, json=BODY)
            stream = await client.post(STREAM, json=BODY)
            assert sync.status_code == (503 if fails else 200)
            assert sync.headers["cache-control"] == stream.headers["cache-control"] == "no-store"
            event, payload = parse(stream)[-1]
            assert event == ("error" if fails else "final")
            assert payload["code"] == sync.json()["code"]
            print(sync.status_code, event, payload["code"])
