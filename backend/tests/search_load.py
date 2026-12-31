"""显式运行的本机有界实验。只接受本次 isolated() 产生的临时配置。"""
import asyncio
import math
import random
import sys
import tracemalloc
from time import perf_counter
from unittest.mock import patch

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.knowledge import search as s
from app.knowledge.store import Knowledge, initialize
from tests.database import isolated
from tests.stack import test_url
from tests.vectors import Vectors


async def plans(engine):
    async with engine.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        for sql in [
            "SELECT 1 FROM knowledge_document WHERE NOT starts_with(pipeline_key,'3:synthetic|') LIMIT 1",
            s._SELECT + " ORDER BY c.embedding <=> '[1,2,3]'::vector,c.id LIMIT 20",
        ]:
            result = await db.execute(text("EXPLAIN (ANALYZE,BUFFERS) "+sql))
            for line in result.scalars():
                print("PLAN",line)


async def measure(engine, size):
    rng = random.Random(55)
    store = Knowledge(engine,Vectors())
    await initialize(engine, store.embed)
    data = "".join(f"# S{i}\nqueue 节点 {rng.randrange(5000)}\n" for i in range(size-1))
    base = await store.put("base","base",data.encode(),True)
    changed = await store.put("update","sample",b"queue marker 0",False)
    assert base["chunkCount"]+changed["chunkCount"]==size
    await plans(engine)
    count = reads = builds = 0
    building = 0.
    active = False
    original = s.build_bm25

    def build(texts):
        nonlocal builds, building
        start = perf_counter()
        index = original(texts)
        if active:
            builds += 1
            building += perf_counter()-start
        return index

    @event.listens_for(engine.sync_engine,"before_cursor_execute")
    def sql(conn,cursor,statement,*args):
        nonlocal count,reads
        if active:
            count += 1
            reads += statement.strip()==s._SELECT.strip()

    async def request():
        start = perf_counter()
        async with asyncio.timeout(10):
            hits = (await s.search(store,query))["hits"]
        assert len(hits)==5
        assert all(h["revision"]==changed["revision"] for h in hits if h["sourceKey"]=="update")
        return hits,(perf_counter()-start)*1000

    with patch.object(s,"build_bm25",build):
        for mode in ("BM25","VECTOR","HYBRID"):
            query = s.Search(query="queue marker",strategy=mode)
            for concurrency in (1,5,10):
                await asyncio.gather(*(request() for _ in range(concurrency)))
                for phase in ("cold","hot","updated"):
                    count = reads = builds = peak = 0
                    building = elapsed = 0.
                    samples = []
                    for _ in range(3):
                        if phase=="cold":
                            store.cached_index = None
                        if phase=="updated":
                            previous = changed["id"],changed["revision"]
                            changed = await store.put("update","sample",f"queue marker {previous[1]}".encode(),
                                                      False,previous)
                        tracemalloc.start()
                        active = True
                        start = perf_counter()
                        try:
                            results = await asyncio.gather(*(request() for _ in range(concurrency)),
                                                           return_exceptions=True)
                            elapsed += perf_counter()-start
                            peak = max(peak,tracemalloc.get_traced_memory()[1])
                        finally:
                            tracemalloc.stop()
                            active = False
                        valid = [r for r in results if not isinstance(r,BaseException)]
                        assert all(hits==valid[0][0] for hits,_ in valid)
                        samples.extend(ms for _,ms in valid)
                        assert engine.pool.checkedout()==0
                    samples.sort()
                    n = len(samples)
                    def percentile(q):
                        return round(samples[math.ceil(q*n)-1],2) if n else "-"
                    print("LOAD",size,mode,concurrency,phase,n,3*concurrency-n,round(n/elapsed,1),
                          percentile(.5),percentile(.95),count,reads,builds,round(building*1000,2),peak//1024)
                    assert n==3*concurrency
                    assert reads==builds==(0 if phase=="hot" or mode=="VECTOR" else 3)


async def main(db):
    print("LOAD chunks mode concurrency phase ok errors req/s p50 p95 sql reads builds buildMs peakKiB")
    for size in (64,512):
        engine = create_async_engine(await test_url(db),pool_size=10,hide_parameters=True)
        try:
            await measure(engine,size)
        finally:
            await engine.dispose()


if __name__=="__main__":
    if sys.platform=="win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    with isolated() as config:
        asyncio.run(main(config))
