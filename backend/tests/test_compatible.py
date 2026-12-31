import asyncio

import httpx
import pytest

from app.compatible import Chat, Embeddings, client
from app.diagnosis.chat import DependencyUnavailable, DiagnosisChat, ProtocolError
from app.diagnosis.workflow import diagnose
from app.knowledge.store import Problem
from app.tools.replay import ReplaySource
from evals.offline import QUEUE_QUESTION, search_runbook
from tests.local_ai import local_ai
from tests.vectors import Vectors
from tests.test_chat import inputs
from app.diagnosis.chat import request_parts

pytestmark = pytest.mark.anyio


async def test_text_without_tools():
    async with local_ai() as (ai,url), client(url,"dummy-test") as http:
        messages, _ = request_parts(inputs())
        reply = await Chat(http,"fake").ainvoke(messages)
        assert "answer" in reply.content and "tools" not in ai.chats[0]
        assert len(ai.chats) == 1


@pytest.mark.parametrize("repeat", [False,True])
async def test_http_roundtrip(repeat):
    async with local_ai() as (ai, url), client(url,"dummy-test") as http:
        ai.repeat = repeat
        source = ReplaySource("R01")
        state = await diagnose(QUEUE_QUESTION, model=DiagnosisChat(Chat(http,"fake-chat")),
                               search=search_runbook, read=source.read, clock=source.clock)
        total = 5 if repeat else 3
        assert len(ai.chats) == state["model_calls"] == total
        assert state["input_tokens"] == total * 7 and state["output_tokens"] == 0
        assert state["stop_reason"] == ("MISSING_EVIDENCE" if repeat else "FINAL")
        last = ai.chats[-1]
        assert ("tools" in last) != repeat
        assert "caseId" not in repr(last)
        for i in range(total-1):
            call = last["messages"][2*i+2]["tool_calls"][0]
            assert call["id"] == last["messages"][2*i+3]["tool_call_id"] == f"q{i+1}"
            assert call["function"]["name"] == ("getQueueStatus" if repeat or i == 0 else "getServiceStatus")
        assert await Embeddings(http,"fake-embed",3)(["a","b"]) == await Vectors()(["a","b"])
        assert ai.batches == [2]
        print("HTTP", total, "chat + 1 embedding")


@pytest.mark.parametrize("status", [401,429,500,200])
async def test_single_http_failure(status, caplog):
    async with local_ai() as (ai,url), client(url,"dummy-test") as http:
        ai.status, ai.malformed = status, True
        with pytest.raises(ProtocolError if status==200 else DependencyUnavailable) as exc:
            await Chat(http,"fake").ainvoke([])
        assert len(ai.chats)==1
        assert all(s not in str(exc.value)+caplog.text for s in ["PRIVATE","dummy-test"])


@pytest.mark.parametrize("cancel", [True, False])
async def test_interrupt(cancel):
    async with local_ai() as (ai,url), client(url,"dummy-test") as http:
        ai.release.clear()
        if not cancel:
            http.timeout = 0.25
        task = asyncio.create_task(Chat(http,"fake").ainvoke([]))
        try:
            await asyncio.wait_for(ai.entered.wait(), 3)
            if cancel:
                task.cancel()
            with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
                await task
            assert len(ai.chats) == 1
        finally:
            ai.release.set()


@pytest.mark.parametrize("values", [[], [(0,[1,2]),(0,[1,2])],[(1,[1,2])],[(0,[])],
                                    [(0,[1])],[(0,[0,0])],[(0,[1,float("inf")])]])
async def test_bad_embeddings(values):
    import json
    data = {"data":[{"index":i,"embedding":v} for i,v in values]}
    transport = httpx.MockTransport(lambda r:httpx.Response(200,content=json.dumps(data)))
    async with httpx.AsyncClient(base_url="http://127.0.0.1",transport=transport) as http:
        with pytest.raises((ProtocolError,Problem)):
            await Embeddings(http,"fake",2)(["x"])


@pytest.mark.parametrize("key", ["", "dummy-test"])
async def test_auth_optional(key):
    async with local_ai() as (ai, url), client(url, key) as http:
        messages, _ = request_parts(inputs())
        await Chat(http, "fake").ainvoke(messages)
        await Embeddings(http, "fake", 3)(["hello"])
        assert ai.auth == [True if key else None] * 2
