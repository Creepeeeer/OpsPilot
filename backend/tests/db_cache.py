import asyncio
import threading
import tracemalloc
from time import perf_counter

import pytest
from sqlalchemy import event

from app.knowledge import search as s
from app.knowledge.store import Knowledge, initialize
from tests.vectors import Vectors

pytestmark = pytest.mark.anyio
query = s.Search(query="queue")


@pytest.mark.parametrize("size", [32, 256])
async def test_cost(engine, monkeypatch, size):
    await initialize(engine, Vectors())
    store = Knowledge(engine, Vectors())
    await store.put("doc", "doc", "".join(f"# S{i}\nqueue 消费进度 {i}\n" for i in range(size)).encode(), True)
    builds = reads = 0
    original = s.build_bm25

    def build(rows):
        nonlocal builds
        builds += 1
        return original(rows)

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def count(conn, cursor, sql, *args):
        nonlocal reads
        if sql.strip() == s._SELECT.strip():
            reads += 1

    monkeypatch.setattr(s, "build_bm25", build)
    expected = None
    for mode in ["off", "cold", "hot"]:
        store.cache_limit = 0 if mode == "off" else 2_000_000
        builds = reads = 0
        times = []
        tracemalloc.start()
        try:
            for _ in range(20):
                if mode == "cold":
                    store.cached_index = None
                start = perf_counter()
                data = (await s.search(store, query))["hits"]
                times.append(round((perf_counter() - start)*1000, 2))
                if expected is None:
                    expected = data
                assert data == expected
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        times.sort()
        print("BENCH", size, mode, reads, builds, times[9], times[18], peak//1024)
        assert reads == builds == (0 if mode == "hot" else 20)
    await s.search(store, s.Search(query="queue", strategy="VECTOR"))
    assert reads == builds == 0


async def test_late_build_and_cancel(engine, monkeypatch):
    await initialize(engine, Vectors())
    store, writer = Knowledge(engine, Vectors()), Knowledge(engine, Vectors())
    old = await writer.put("doc","test",b"queue 1",True)
    await initialize(engine, Vectors())
    original = s.build_bm25
    entered, resume = threading.Event(), threading.Event()
    calls = []

    def slow(texts):
        calls.append(len(texts))
        if len(calls) == 1:
            entered.set()
            assert resume.wait(10)
        return original(texts)

    monkeypatch.setattr(s, "build_bm25", slow)
    pending = asyncio.create_task(s.search(store,query))
    assert await asyncio.to_thread(entered.wait, 5)
    joined = asyncio.Event()
    index_for = s.index_for

    async def signal(*args):
        result = await index_for(*args)
        joined.set()
        return result

    monkeypatch.setattr(s,"index_for",signal)
    other = asyncio.create_task(s.search(store,query))
    await asyncio.wait_for(joined.wait(), 5)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await writer.put("doc","test",b"queue 2",True,(old["id"],1))
    new = await s.search(store,query)
    resume.set()
    assert (await other)["hits"][0]["revision"] == 1
    assert new["hits"] == (await s.search(store,query))["hits"]
    assert new["hits"][0]["revision"] == 2 and calls == [1,1]
    await writer.delete(int(old["id"]),2)
    monkeypatch.setattr(s, "build_bm25", lambda _: 1/0)
    with pytest.raises(ZeroDivisionError):
        await s.search(store,query)
    monkeypatch.setattr(s, "build_bm25", slow)
    assert not (await s.search(store,query))["hits"] and calls == [1,1,0]
    assert engine.pool.checkedout()==0
