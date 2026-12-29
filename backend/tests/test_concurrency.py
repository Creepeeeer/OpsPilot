import asyncio
import json
from collections import Counter

import httpx
import pytest

from app import main
from app.diagnosis.workflow import _model_input
from app.tools.executor import ToolCall
from app.tools.observations import QueueQuery
from app.tools.replay import ReplaySource
from evals.demo import create_demo
from evals.offline import offline_model
from tests.server import serve
from tests.test_demo import BODY
from tests.test_stream import STREAM, parse

pytestmark = pytest.mark.anyio


def test_schema_isolation():
    state = {"question": "排队", "documents": [], "tool_attempts": 0, "messages": ()}
    first = _model_input(state, 1)
    second = _model_input(state, 9)
    assert first.tools["queryLogs"]["properties"]["windowMinutes"]["maximum"] == 1
    first.tools["queryLogs"]["properties"].clear()
    assert second.tools["queryLogs"]["properties"]["windowMinutes"]["maximum"] == 9
    assert _model_input(state, 9) == second
    assert not _model_input({**state, "tool_attempts": 4}, 9).tools


async def test_interleaved_streams_and_local_cache(monkeypatch):
    demo = create_demo()
    read = ReplaySource.read
    visits = Counter()
    barrier = asyncio.Barrier(5)
    release, blocked, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def controlled(source, query):
        visits[source] += 1
        if isinstance(query, QueueQuery):
            if not blocked.is_set():
                blocked.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()
            await barrier.wait()
            item = await read(source, query)
            if item.status == "TIMEOUT":
                raise TimeoutError
            await release.wait()
            return item
        return await read(source, query)

    async def repeat_queue(inputs):
        if len(inputs.messages) == 1 and inputs.messages[0].data:
            return ToolCall("repeat", "getQueueStatus", {})
        return await offline_model(inputs)

    demo.dependency_overrides[main.get_model] = lambda: repeat_queue
    monkeypatch.setattr(ReplaySource, "read", controlled)
    async with serve(demo) as url, httpx.AsyncClient(base_url=url, trust_env=False) as client:
        async with asyncio.timeout(8), asyncio.TaskGroup() as group:
            async with client.stream("POST", STREAM, json=BODY) as slow:
                lines = slow.aiter_lines()
                assert await anext(lines) == "event: progress"
                ids = {json.loads((await anext(lines))[6:])["requestId"]}
                await blocked.wait()
                cases = ["R01", "R02", "R01", "R03"]
                tasks = [group.create_task(client.post(STREAM, json=BODY | {"caseId": case}))
                         for case in cases]
                await barrier.wait()
                await tasks[-1]
                assert not any(task.done() for task in tasks[:-1])
            await closed.wait()
            release.set()
        assert slow.is_closed
        assert sorted(visits.values()) == [1, 1, 2, 2, 3]
        for case, task in zip(cases, tasks, strict=True):
            events = parse(task.result())
            ids.add(events[0][1]["requestId"])
            data = events[-1][1]["data"]
            assert data["caseId"] == case
            attempts, snippets = {
                "R01": (3, ["ready=36", "worker=STOPPED"]),
                "R02": (4, ["ready=0", "dispatcherEnabled=false", "accepted=12"]),
                "R03": (1, ["TIMEOUT"]),
            }[case]
            assert data["usage"]["toolAttempts"] == attempts
            assert data["usage"]["modelCalls"] == attempts + 1
            observations = data["observations"]
            assert [o["id"] for o in observations] == [f"T{i+1}" for i in range(len(snippets))]
            assert [o["id"] for o in observations if o["status"] == "OK"] == [
                ref for ref in data["evidenceIds"] if ref.startswith("T")]
            for o, text in zip(observations, snippets, strict=True):
                assert text in o["summary"]
        assert len(ids) == 5


async def test_repeated_disconnect_then_slow_reader(monkeypatch):
    demo = create_demo()
    streams, tasks = [], []
    entered, cleaned, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = main.EventStream.__call__

    async def tracked(self, *args, **kwargs):
        streams.append(self.body_iterator)
        try:
            await original(self, *args, **kwargs)
        finally:
            finished.set()

    async def block(inputs):
        tasks.append(asyncio.current_task())
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    monkeypatch.setattr(main.EventStream, "__call__", tracked)
    demo.dependency_overrides[main.get_model] = lambda: block
    async with serve(demo) as url, httpx.AsyncClient(base_url=url, trust_env=False) as client:
        async with asyncio.timeout(8):
            for _ in range(3):
                for event in (entered, cleaned, finished):
                    event.clear()
                async with client.stream("POST", STREAM, json=BODY) as response:
                    await entered.wait()
                await cleaned.wait()
                await finished.wait()
                assert response.is_closed and tasks[-1].done()
                assert streams[-1].ag_frame is None
            assert len(tasks) == 3
            demo.dependency_overrides[main.get_model] = lambda: offline_model
            finished.clear()
            async with client.stream("POST", STREAM, json=BODY) as response:
                lines = response.aiter_lines()
                assert await anext(lines) == "event: progress"
                # 暂停消费，直到另一请求和本次服务端生成器都已结束。
                assert (await client.get("/api/status")).status_code == 200
                await finished.wait()
                rest = [line async for line in lines]
                assert [s for s in rest if s.startswith("event:")] == [
                    "event: observation", "event: observation", "event: final"]
                assert json.loads(rest[-2][6:])["data"]["status"] == "SUPPORTED"
            assert response.is_closed and all(g.ag_frame is None for g in streams)
    assert client.is_closed
