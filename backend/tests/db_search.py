import httpx
import pytest

from app.knowledge.store import Knowledge, initialize
from app.main import create_app
from tests.vectors import Vectors


@pytest.mark.anyio
async def test_search(engine):
    class Directions(Vectors):
        async def __call__(self, texts):
            return [[1,0,0] if "queue" in t else [0,1,0] for t in texts]

    store = Knowledge(engine, Directions())
    await initialize(engine, store.embed)
    app = create_app()
    app.state.knowledge = store
    old = await store.put("sample","guide",b"# a\nqueue\n# b\nqueue\n# c\nother",True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async def post(strategy, q="queue"):
            return await client.post("/api/retrieval/search",json={"strategy":strategy,"query":q})
        for strategy in ["BM25","VECTOR","HYBRID"]:
            data = (await post(strategy)).json()["data"]
            hits = data["hits"]
            print(strategy, [(h["sourceKey"],h["sectionPath"],h["keywordRank"],h["vectorRank"]) for h in hits])
            assert [h["sectionPath"] for h in hits] == (["a","b"] if strategy=="BM25" else ["a","b","c"])
            assert int(hits[0]["chunkId"]) < int(hits[1]["chunkId"])
            assert hits[0]["id"] == "D1" and (hits[0]["rrfScore"] is None) == (strategy!="HYBRID")
        assert not (await post("BM25","zzz")).json()["data"]["hits"]
        assert (await post("HYBRID","zzz")).json()["data"]["hits"][0]["keywordRank"] is None
        await store.put("sample","new",b"queue new",True,(old["id"],1))
        assert (await post("HYBRID")).json()["data"]["hits"][0]["revision"] == 2
        store.embed = Vectors(model="other")
        assert (await post("VECTOR")).json()["code"] == "MODEL_MISMATCH"
        store.embed = None
        assert (await post("HYBRID")).status_code == 503
        assert (await post("BM25")).json()["data"]["hits"][0]["excerpt"] == "queue new"


@pytest.mark.anyio
async def test_rerank(engine):
    from fastapi import FastAPI
    from functools import partial
    from app.compatible import client, post
    from app.knowledge.search import Search, search
    from tests.server import serve

    app, calls = FastAPI(), []

    @app.post("/rerank")
    async def rank(body: dict):
        calls.append(body)
        return [dict(index=i, score=float(i==5)) for i in range(6)] if len(calls)==1 else []

    await initialize(engine, Vectors())
    async with serve(app) as base, client(base, "") as http:
        store = Knowledge(engine, Vectors(), reranker=partial(post,http,"rerank"))
        await store.put("guide","test","".join(f"# H{i}\nqueue {i}\n" for i in range(6)).encode(), True)
        q = Search(query="queue",strategy="BM25")
        first = await search(store,q)
        assert not calls and len(first["hits"]) == 5
        q.rerank = True
        result = await search(store,q)
        hit = result["hits"][0]
        assert result["rerankApplied"] and hit["id"]=="D1" and hit["keywordRank"]==6
        assert hit["revision"]==1 and hit["rerankScore"]==1 and len(result["hits"])==5
        assert calls == [dict(query="queue",documents=[f"queue {i}" for i in range(6)])]
        from app.meter import Meter, current
        meter = Meter()
        token = current.set(meter)
        try:
            fallback = await search(store,q)
        finally:
            current.reset(token)
        assert meter.cache["bm25"] == 1 and meter.calls["rerank"]["failed"] == 1
        assert not fallback["rerankApplied"] and fallback["warnings"]==["RERANK_UNAVAILABLE"]
        assert first["hits"] == fallback["hits"]
