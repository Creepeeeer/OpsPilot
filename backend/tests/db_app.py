from dataclasses import replace

import httpx
import pytest

from app.main import create_app
from evals.demo import create_demo
from tests.stack import stack, upload
from tests.test_demo import BODY, URL
from tests.test_stream import parse


@pytest.mark.anyio
async def test_configured_app(database):
    async with stack(database) as (app, ai, client, config):
        http = app.state.chat.http
        assert (await client.get("/api/capabilities")).json()["data"] == {
            "mode":"KNOWLEDGE", "readable":True, "embedding":True, "chat":True, "replay":True}
        assert (await upload(client,"# 消费\n排队检查 Worker")).json()["data"]["revision"] == 1
        for strategy in ("BM25","VECTOR","HYBRID"):
            res = await client.post("/api/retrieval/search",json={"query":"排队","strategy":strategy})
            assert res.json()["data"]["hits"][0]["revision"] == 1
        qa = await client.post("/api/answers",json={"question": BODY["question"]})
        assert qa.json()["data"]["citations"][0]["title"] == "合成手册"
        assert len(ai.chats)==1 and "tools" not in ai.chats[0]
        sync = (await client.post(URL,json=BODY)).json()["data"]
        streamed = parse(await client.post(URL+"/stream",json=BODY))[-1][1]["data"]
        assert sync["status"] == streamed["status"] == "SUPPORTED"
        assert sync["usage"]["toolAttempts"] == 2 and len(ai.chats) == 7
        before = len(ai.batches)
        for settings in [replace(config,enabled=False), replace(config,chat_model="")]:
            ordinary = create_app(settings)
            async with ordinary.router.lifespan_context(ordinary), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=ordinary), base_url="http://test") as c:
                assert (await c.get("/api/documents")).json()["data"]["total"] == 1
                for mode in ("BM25","HYBRID"):
                    result = await c.post("/api/retrieval/search",json={"query":"排队","strategy":mode})
                    assert result.status_code == (503 if mode=="HYBRID" and not settings.enabled else 200)
                if not settings.enabled:
                    assert (await upload(c,"disabled")).status_code == 503
                    assert len(ai.batches) == before
        demo = create_demo()
        async with demo.router.lifespan_context(demo), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=demo),base_url="http://test") as c:
            assert (await upload(c,"replay")).status_code == 404
            assert (await c.get("/api/capabilities")).status_code == 404
            assert (await c.post(URL,json=BODY)).json()["data"]["usage"]["inputTokens"] is None
        assert len(ai.chats)==7 and (await client.get("/api/documents")).json()["data"]["total"] == 1
    assert http.is_closed and app.state.knowledge is None
