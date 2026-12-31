import asyncio

import httpx
import pytest
from sqlalchemy import text

from app.knowledge.store import Knowledge, Problem, initialize
from app.main import create_app
from tests.vectors import Vectors

pytestmark = pytest.mark.anyio


async def test_documents(engine):
    embed = Vectors()
    await initialize(engine, embed)
    demo = create_app()
    store = demo.state.knowledge = Knowledge(engine, embed)
    url = "/api/documents"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=demo), base_url="http://test") as client:
        async def post(title, data=b"one", rev=None):
            fields = {"documentId":item["id"], "expectedRevision":rev} if rev else {}
            return await client.post(url, data={"sourceKey":"test", "title":title, **fields}, files={"file":("x.md", data)})
        item = (await post("first")).json()["data"]
        assert item["action"] == "CREATED"
        assert (await post("first")).json()["data"]["action"] == "UNCHANGED"
        assert embed.batches == [1, 1]
        assert (await post("second", rev=1)).json()["data"]["revision"] == 2
        path = url + "/" + item["id"]
        assert (await client.delete(path+"?revision=1")).status_code == 409
        assert (await client.delete(path)).status_code == 400
        store.embed = Vectors(fault="second")
        assert (await post("bad", b"# x\na\n"*18, rev=2)).status_code == 503
        assert (await client.get(url)).json()["data"]["records"][0]["title"] == "second"
        assert (await client.delete(path+"?revision=2")).status_code == 200
        assert (await client.delete(path+"?revision=2")).status_code == 404
        async with store.sessions() as session:
            assert await session.scalar(text("SELECT count(*) FROM knowledge_chunk")) == 0


async def test_race(engine):
    await initialize(engine, Vectors())
    barrier = asyncio.Barrier(2)

    class Block(Vectors):
        async def __call__(self, texts):
            await asyncio.wait_for(barrier.wait(), 5)
            return await super().__call__(texts)

    old = await Knowledge(engine, Vectors()).put("one","one",b"old",True)
    results = await asyncio.gather(*(Knowledge(engine, Block()).put("one", t, b"new", True, (old["id"], 1))
                                     for t in ("a","b")), return_exceptions=True)
    assert sorted(x.status if isinstance(x, Problem) else x["revision"] for x in results) == [2,409]
