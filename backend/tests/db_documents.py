import asyncio
import json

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
        created = (await post("first")).json()
        assert created["metrics"]["calls"]["embedding"]["success"] == 1
        item = created["data"]
        assert item["action"] == "CREATED"
        assert (await post("first")).json()["data"]["action"] == "UNCHANGED"
        assert embed.batches == [1, 1]
        assert (await post("second", rev=1)).json()["data"]["revision"] == 2
        path = url + "/" + item["id"]
        assert (await client.delete(path+"?revision=1")).status_code == 409
        assert (await client.delete(path)).status_code == 400
        store.embed = Vectors(fault="second")
        assert (await post("bad", "".join(f"# x{i}\na\n" for i in range(18)).encode(), rev=2)).status_code == 503
        assert store.embed.batches == [16,2]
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


@pytest.mark.anyio
async def test_incremental(engine):
    await initialize(engine, Vectors())
    embed = Vectors()
    store = Knowledge(engine, embed)
    previous = None
    base = "# A\na\n# B\nb\n# C\nc\n# C\nc\n"
    middle = base.replace("b", "changed")
    front = "# X\nx\n" + middle
    rename = front.replace("# B", "# D")
    last_id = 0
    for body, encoded in [(base,3),(base,0),(middle,1),(front,1),(rename,1),(middle.replace("# B","# D"),0)]:
        before = len(embed.batches)
        doc = await store.put("inc", "test", body.encode(), True, previous)
        previous = doc["id"], doc["revision"]
        assert embed.batches[before:] == ([encoded] if encoded else [])
        async with store.sessions() as session:
            rows = (await session.execute(text(
                "SELECT id,section_path,body,embedding::text FROM knowledge_chunk ORDER BY ordinal"
            ))).all()
        if doc["action"] != "UNCHANGED":
            assert rows[0].id > last_id
        last_id = rows[-1].id
        all_text = [f"{r.section_path} {r.body}" for r in rows]
        assert [json.loads(r[3]) for r in rows] == await Vectors()(all_text)
        print("ENCODE", doc["revision"], encoded, len(rows))
    store.embed = Vectors(model="incompatible")
    with pytest.raises(Problem) as error:
        await store.put("inc", "test", base.encode(), True, previous)
    assert error.value.code == "MODEL_MISMATCH" and not store.embed.batches
