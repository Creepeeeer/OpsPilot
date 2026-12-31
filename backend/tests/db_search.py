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
