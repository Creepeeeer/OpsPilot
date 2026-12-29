import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app, get_model
from app.tools.executor import ToolCall
from evals.demo import create_demo
from evals.offline import offline_model
from tests.server import serve
from tests.test_demo import BODY, URL

STREAM = URL + "/stream"


@pytest.mark.parametrize("case,count", [("R02", "accepted=12"), ("R07", "sandbox_connection_failed=8")])
@pytest.mark.parametrize("window", [1, 5, 15])
def test_window_and_source(case, count, window):
    with TestClient(create_demo()) as client:
        demo = client.get("/api/demo").json()["data"]
        assert demo["logWindows"] == [5]
        scenario = next(c for c in demo["cases"] if c["caseId"] == case)
        events = parse(client.post(STREAM, json=BODY | scenario | {"windowMinutes": window}))
    readings = [value for name, value in events if name == "observation"]
    report = events[-1][1]["data"]
    for item, final in zip(readings, report["observations"], strict=True):
        assert final.items() <= item.items()
    assert all(i["status"] == "OK" and i["timeBasis"] == "SOURCE" for i in readings[:-1])
    log = readings[-1]
    assert log["arguments"]["windowMinutes"] == window
    if window == 5:
        assert count in log["summary"] and report["status"] == "SUPPORTED"
    else:
        assert log["summary"] == "UNAVAILABLE" and log["observedAt"] is None
        assert "timeBasis" not in log and report["status"] == "INSUFFICIENT"


def parse(response):
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.strip().split("\n\n"):
        name, data = block.splitlines()
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    assert len({data["requestId"] for _, data in events}) == 1
    assert [name for name, _ in events if name in ("error", "final")] == [events[-1][0]]
    return events


@pytest.mark.parametrize("case", ["R01", "R02", "R03"])
def test_stream_matches_sync_in_one_execution(case):
    demo = create_demo()
    model = AsyncMock(wraps=offline_model)
    demo.dependency_overrides[get_model] = lambda: model
    with TestClient(demo) as client:
        body = BODY | {"caseId": case}
        sync = client.post(URL, json=body).json()["data"]
        model.reset_mock()
        events = parse(client.post(STREAM, json=body))
        assert [event for event, _ in events] == ["progress"] + ["observation"] * len(sync["observations"]) + ["final"]
        assert events[0][1]["stage"] == "RETRIEVED"
        assert model.await_count == sync["usage"]["modelCalls"]
        final = events[-1][1]["data"]
        for result in (sync, final):
            del result["usage"]["elapsedMs"]
        assert final == sync
        print(case, [(name, d.get("id", d.get("stage", d.get("code")))) for name, d in events])


def test_preflight_and_stream_failure():
    demo = create_demo()
    with TestClient(app) as normal, TestClient(demo) as client:
        assert normal.post(STREAM, json=BODY).status_code == 503
        for change, code in [({"windowMinutes": 0}, 400), ({"caseId": "R99"}, 404)]:
            response = client.post(STREAM, json=BODY | change)
            assert response.status_code == code and response.json()["data"] is None
        demo.dependency_overrides[get_model] = lambda: AsyncMock(side_effect=RuntimeError("PRIVATE"))
        res = client.post(STREAM, json=BODY)
        assert [name for name, _ in parse(res)] == ["progress", "error"]
        assert "PRIVATE" not in res.text


def test_budget_and_timeout_return_verified_partial_report():
    demo = create_demo()
    with TestClient(demo) as client:
        for model, reason in [(AsyncMock(return_value=ToolCall("id", "getQueueStatus", {})), "LIMIT"),
                              (AsyncMock(side_effect=TimeoutError), "TIMEOUT")]:
            demo.dependency_overrides[get_model] = lambda: model
            events = parse(client.post(STREAM, json=BODY))
            final = events[-1][1]["data"]
            assert events[-1][0] == "final" and final["stopReason"] == reason
            assert final["status"] == "INSUFFICIENT"
            assert len(final["observations"]) == (1 if reason == "LIMIT" else 0)


@pytest.mark.anyio
async def test_real_disconnect_cancels_blocked_model():
    demo = create_demo()
    entered, cleaned = asyncio.Event(), asyncio.Event()

    async def blocked(inputs):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    model = AsyncMock(side_effect=blocked)
    demo.dependency_overrides[get_model] = lambda: model
    async with serve(demo) as address, httpx.AsyncClient(base_url=address, trust_env=False) as client:
        async with client.stream("POST", STREAM, json=BODY) as res:
            assert await anext(res.aiter_lines()) == "event: progress"
            await asyncio.wait_for(entered.wait(), 3)
        await asyncio.wait_for(cleaned.wait(), 3)
        model.assert_awaited_once()
