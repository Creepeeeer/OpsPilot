import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.diagnosis.report import ObservationSummary
from app.tools.executor import ToolCall, ToolExecutor, summarize
from app.tools.observations import LogQuery, QueueData, QueueQuery, ServiceQuery
from app.tools.rabbitmq import QueueTarget, RabbitQueueSource

pytestmark = pytest.mark.anyio
NOW = datetime(2027, 1, 20, 8, tzinfo=UTC)
TARGET = QueueTarget("https://broker.invalid:15671", "/", "a/b #?%队",
                     httpx.BasicAuth("mock-user", "fake-test-only"))
QUERY = QueueQuery()
VALUES = {"messages_ready": 7, "messages_unacknowledged": 3, "consumers": 2}


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True,
                             trust_env=False)


@pytest.mark.parametrize("values", [VALUES, dict.fromkeys(VALUES, 0)])
async def test_only_encoded_get_and_local_time(values):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=values | {"name": TARGET.queue, "vhost": "/",
                                                 "consumer_details": ["PRIVATE"]})

    async with client_for(handler) as client:
        source = RabbitQueueSource(TARGET, client, lambda: NOW)
        result = await source.read(QUERY, remaining=0.75)
    assert len(seen) == 1
    request, = seen
    assert request.method == "GET" and request.content == b""
    assert request.url.host == "broker.invalid" and request.url.port == 15671
    assert request.url.raw_path == b"/api/queues/%2F/a%2Fb%20%23%3F%25%E9%98%9F"
    assert request.headers["Authorization"].startswith("Basic ")
    assert set(request.extensions["timeout"].values()) == {0.75}
    assert result.data == QueueData(ready=values["messages_ready"],
                                   unacked=values["messages_unacknowledged"], consumers=values["consumers"])
    assert result.status == "OK" and result.observed_at == NOW and result.time_basis == "LOCAL_READ"
    assert ObservationSummary.from_item("T1", result).time_basis == "LOCAL_READ"
    assert result.at(NOW + timedelta(seconds=61)).status == "STALE"
    assert "PRIVATE" not in result.model_dump_json() and "fake-test-only" not in repr(source)


@pytest.mark.parametrize("code", [301, 302, 307, 308, 401, 403, 404, 429, 500, 503])
async def test_http_errors_never_follow_retry_or_echo(code, caplog):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(code, headers={"Location": "https://elsewhere.invalid/"},
                              content=b"PRIVATE_RESPONSE")

    async with client_for(handler) as client:
        result = await RabbitQueueSource(TARGET, client).read(QUERY)
    assert len(requests) == 1 and requests[0].method == "GET"
    assert result.status == ("DENIED" if code in (401, 403) else "UNAVAILABLE")
    assert result.data is None and result.observed_at is None
    assert summarize(result) == result.status
    assert "PRIVATE_RESPONSE" not in caplog.text + result.model_dump_json()
    assert "fake-test-only" not in caplog.text


@pytest.mark.parametrize("payload", [
    {}, [], VALUES | {"consumers": None}, VALUES | {"messages_ready": -1},
    VALUES | {"consumers": "2"}, VALUES | {"messages_unacknowledged": 1.0},
    VALUES | {"consumers": True}, VALUES | {"name": "other"}, VALUES | {"vhost": "other"},
    b"{PRIVATE_RESPONSE",
])
async def test_bad_payload_is_unknown(payload):
    response = (httpx.Response(200, content=payload) if isinstance(payload, bytes)
                else httpx.Response(200, json=payload))
    async with client_for(lambda request: response) as client:
        result = await RabbitQueueSource(TARGET, client).read(QUERY)
    assert result.status == "UNAVAILABLE" and result.data is None


@pytest.mark.parametrize("error,expected", [(httpx.ConnectError, "UNAVAILABLE"),
                                            (httpx.ReadTimeout, "TIMEOUT")])
async def test_transport_failure(error, expected):
    def fail(request):
        raise error("PRIVATE_RESPONSE")

    async with client_for(fail) as client:
        result = await RabbitQueueSource(TARGET, client).read(QUERY)
    assert result.status == expected and result.data is None
    assert "PRIVATE_RESPONSE" not in result.model_dump_json()


async def test_budget_cancellation_and_missing_tools():
    entered = asyncio.Event()
    calls = []

    async def block(request):
        calls.append(request)
        entered.set()
        await asyncio.Event().wait()

    async with client_for(block) as client:
        source = RabbitQueueSource(TARGET, client)
        for query in (ServiceQuery(service="worker"), LogQuery(service="backend", windowMinutes=5)):
            assert (await source.read(query)).status == "UNAVAILABLE"
        assert (await source.read(QUERY, remaining=0)).status == "TIMEOUT"
        now = 0.0
        executor = ToolExecutor(source.read, clock=source.clock, monotonic=lambda: now)
        for field in ("url", "path", "auth", "queue", "vhost"):
            reply, = await ToolExecutor(source.read, clock=source.clock).execute(
                ToolCall("x", QUERY.tool, {field: "other"}))
            assert reply.status == "DENIED"
        assert not calls
        now = executor.deadline - 0.05
        reply, = await executor.execute(ToolCall("x", QUERY.tool, {}))
        assert reply.status == "TIMEOUT" and len(calls) == 1
        entered.clear()
        task = asyncio.create_task(source.read(QUERY))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(calls) == 2


@pytest.mark.parametrize("config", [
    {"origin": "https://user@broker.invalid"}, {"origin": "https://broker.invalid/api"},
    {"origin": "https://broker.invalid?x"}, {"origin": "https://broker.invalid#x"},
    {"origin": "http://unsafe.invalid"}, {"vhost": ".."}, {"queue": ""}, {"queue": "."},
])
def test_invalid_target(config):
    with pytest.raises(ValueError):
        replace(TARGET, **config)


def test_no_live_probe(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("默认应用不应访问管理地址")

    monkeypatch.setenv("RABBITMQ_ORIGIN", TARGET.origin)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    with TestClient(create_app()) as client:
        body = {"target": "creepoj", "mode": "LIVE", "question": "排队"}
        for path in ("/api/diagnoses", "/api/diagnoses/stream"):
            assert client.post(path, json=body).status_code == 503
            assert client.post(path, json=body | {"url": TARGET.origin}).status_code == 400
