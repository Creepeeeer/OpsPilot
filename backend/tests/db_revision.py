import asyncio

import pytest

from tests.stack import stack, upload


@pytest.mark.anyio
async def test_visible_revisions(database):
    async with stack(database) as (app, ai, client, config):
        async def put(title, text, action, revision, calls):
            before = len(ai.batches)
            fields = dict(documentId=doc,expectedRevision=revision-1) if action=="REPLACED" else {}
            data = (await upload(client,text,title,**fields)).json()["data"]
            assert (data["revision"],data["action"],data["chunkCount"]) == (revision,action,1)
            assert len(ai.batches) - before == calls
            print(action, revision, "批次", calls)
            return data["id"]

        async def ask():
            return await client.post("/api/answers", json={"question":"校准周期"})

        async def verify(rev, seconds):
            for mode in ("VECTOR","BM25","HYBRID"):
                data = await client.post("/api/retrieval/search",json={"query":"校准周期","strategy":mode})
                hit, = data.json()["data"]["hits"]
                assert hit["revision"] == rev and seconds in hit["excerpt"]
            result = (await ask()).json()["data"]
            cite, = result["citations"]
            assert cite["revision"] == rev and result["answer"] == cite["excerpt"] == hit["excerpt"]

        old, new = "合成测试校准周期 37 秒", "合成测试校准周期 53 秒"
        doc = await put("原名",old,"CREATED",1,1)
        await verify(1,"37")
        assert await put("原名",old,"UNCHANGED",1,0) == doc
        assert await put("改名",old,"REPLACED",2,1) == doc
        await verify(2,"37")
        ai.entered.clear()
        ai.release.clear()
        pending = asyncio.create_task(ask())
        try:
            await asyncio.wait_for(ai.entered.wait(), 4)
            assert app.state.knowledge.engine.pool.checkedout() == 0
            assert await put("改名",new,"REPLACED",3,1) == doc
        finally:
            ai.release.set()
        prior = (await pending).json()["data"]
        assert prior["answer"] == old and prior["citations"][0]["revision"] == 2
        await verify(3,"53")
        ai.fail_batch = len(ai.batches)+2
        assert (await upload(client, "".join(f"# section{i}\n校准周期\n" for i in range(17)), documentId=doc, expectedRevision=3)).status_code == 503
        await verify(3,"53")
        ai.bad_ref = True
        assert (await ask()).json()["code"] == "INVALID_EVIDENCE"
        path = "/api/documents/" + doc
        assert (await client.delete(path+"?revision=2")).status_code == 409
        assert (await client.delete(path+"?revision=3")).status_code == 200
        count = len(ai.chats)
        assert (await ask()).json()["data"]["status"] == "INSUFFICIENT"
        assert len(ai.chats) == count and all("tools" not in c for c in ai.chats)


@pytest.mark.anyio
async def test_stale_page(database):
    async with stack(database) as (_, ai, client, _):
        old, new = "校准周期 37 秒", "校准周期 53 秒"
        doc = (await upload(client, old)).json()["data"]["id"]
        seen = dict(documentId=doc, expectedRevision=1)
        assert (await upload(client, new, **seen)).json()["data"]["revision"] == 2
        before = len(ai.batches)
        for fields in (seen, {}):
            result = await upload(client, old, **fields)
            assert result.status_code == 409 and result.json()["code"] == "REVISION_CONFLICT"
        assert len(ai.batches) == before
        for strategy in ("BM25", "VECTOR", "HYBRID"):
            res = await client.post("/api/retrieval/search", json={"query":"校准周期","strategy":strategy})
            assert res.json()["data"]["hits"][0]["excerpt"] == new
        assert (await client.post("/api/answers", json={"question":"校准周期"})).json()["data"]["answer"] == new
        assert (await upload(client, old, documentId=doc, expectedRevision=2)).json()["data"]["revision"] == 3
        assert (await client.delete(f"/api/documents/{doc}?revision=3")).is_success
        assert (await upload(client, new)).json()["data"]["id"] != doc
        assert (await upload(client, old, **seen)).status_code == 409
