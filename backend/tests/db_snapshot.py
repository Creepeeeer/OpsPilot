import asyncio

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.knowledge import search
from app.knowledge.store import Knowledge, Problem, initialize
from app.main import create_app
from tests.vectors import Vectors

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("other,existing", [(False, False), (True, False), (False, True)])
async def test_concurrent_http_writes(engine, other, existing):
    await initialize(engine, Vectors())
    barrier = asyncio.Barrier(2)
    if existing:
        first = await Knowledge(engine, Vectors()).put("a", "old", b"old", True)

    class SyncVectors(Vectors):
        async def __call__(self, texts):
            # 两个请求已经读完同一旧版本，尚未进入写事务。
            await asyncio.wait_for(barrier.wait(), 5)
            return await super().__call__(texts)

    async def submit(i):
        expected = dict(documentId=first["id"], expectedRevision=1) if existing else {}
        app = create_app()
        app.state.knowledge = Knowledge(engine, SyncVectors("other" if i and other else "synthetic"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            return await c.post("/api/documents", data={"sourceKey":"b" if other and i else "a", "title":str(i), **expected},
                                files={"file": ("test.md", str(i).encode())})

    responses = await asyncio.gather(submit(0), submit(1))
    assert sorted(r.status_code for r in responses) == [200,409]
    winner = next(i for i,r in enumerate(responses) if r.status_code == 200)
    error = responses[1-winner].json()["code"]
    assert error == ("MODEL_MISMATCH" if other else "REVISION_CONFLICT")
    store = Knowledge(engine)
    doc, = (await store.documents(1, 20))["records"]
    assert doc["revision"] == 1 + existing and doc["title"] == str(winner)
    hit, = (await search.search(store, search.Search(query=str(winner), strategy="BM25")))["hits"]
    assert hit["excerpt"] == str(winner)
    print("并发首次/覆盖", existing, doc["revision"], error)


async def test_rollback_and_delete_race(engine):
    await initialize(engine, Vectors())
    store = Knowledge(engine, Vectors())
    first = await store.put("a","old",b"original",True)
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE knowledge_chunk ADD CHECK (ordinal < 1)"))
    before = (await search.search(store, search.Search(query="original")))["hits"]
    cached = store.cached_index
    with pytest.raises(IntegrityError):
        await store.put("a","bad",b"# a\na\n# b\nb",True,(first["id"],1))
    hit, = (await search.search(store, search.Search(query="original")))["hits"]
    assert [hit] == before and store.cached_index is cached
    assert (hit["revision"], hit["title"], hit["excerpt"]) == (1,"old","original")
    started, resume = asyncio.Event(), asyncio.Event()

    class Block(Vectors):
        async def __call__(self, texts):
            started.set()
            await asyncio.wait_for(resume.wait(), 5)
            return await super().__call__(texts)

    store.embed = Block()
    update = asyncio.create_task(store.put("a","new",b"new",True,(first["id"],1)))
    await asyncio.wait_for(started.wait(), 5)
    assert engine.pool.checkedout() == 0
    await store.delete(int(first["id"]),1)
    resume.set()
    with pytest.raises(Problem) as error:
        await update
    assert error.value.status == 409 and (await store.documents(1,1))["total"] == 0


async def test_hybrid_single_snapshot(engine, monkeypatch):
    await initialize(engine, Vectors())
    store = Knowledge(engine, Vectors())
    query = search.Search(query="cycle")
    first = await store.put("a","old",b"cycle 37",False)
    original = search.nearest
    selected, updated = asyncio.Event(), asyncio.Event()

    async def pause(session, vector):
        rows = await original(session, vector)
        selected.set()
        await asyncio.wait_for(updated.wait(), 5)
        return rows

    monkeypatch.setattr(search, "nearest", pause)
    pending = asyncio.create_task(search.search(store, query))
    await asyncio.wait_for(selected.wait(), 5)
    await store.put("a","new",b"cycle 53",False,(first["id"],1))
    updated.set()
    old, = (await pending)["hits"]
    new, = (await search.search(store,query))["hits"]
    for hit, rev, title, content in [(old,1,"old","cycle 37"), (new,2,"new","cycle 53")]:
        assert (hit["title"], hit["sectionPath"], hit["revision"], hit["excerpt"]) == (title,title,rev,content)
        assert hit["vectorRank"] == hit["keywordRank"] == 1
    assert old["chunkId"] != new["chunkId"]
    print("混合快照", old["revision"], new["revision"])


@pytest.mark.parametrize("action", ["rollback","delete","cancel"])
async def test_during_snapshot(engine,monkeypatch,action):
    await initialize(engine,Vectors())
    store = Knowledge(engine,Vectors())
    doc = await store.put("doc","v1",b"cycle 37",False)
    ready, release = asyncio.Event(), asyncio.Event()
    original = search.nearest

    async def pause(session,vector):
        rows = await original(session,vector)
        ready.set()
        await asyncio.wait_for(release.wait(),5)
        return rows

    monkeypatch.setattr(search,"nearest",pause)
    q = search.Search(query="cycle")
    task = asyncio.create_task(search.search(store,q))
    await asyncio.wait_for(ready.wait(),5)
    if action=="rollback":
        async with engine.connect() as db:
            await db.execute(text("DELETE FROM knowledge_document WHERE id=:i"),{"i":int(doc["id"])})
            await db.rollback()
    elif action=="delete":
        await store.delete(int(doc["id"]),1)
    else:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    release.set()
    if action!="cancel":
        hit, = (await task)["hits"]
        assert hit["revision"]==1 and hit["vectorRank"]==hit["keywordRank"]==1
    assert bool((await search.search(store,q))["hits"]) == (action!="delete")
    assert engine.pool.checkedout()==0
