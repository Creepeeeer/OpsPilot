import asyncio
import json

import httpx
import pytest
from sqlalchemy import text

from app.diagnosis.trace import Trace
from app.main import create_app
from tests.stack import stack
from tests.test_demo import BODY, URL
from tests.test_stream import parse

pytestmark = pytest.mark.anyio
PATH = "/api/traces/"


async def test_history(database, caplog):
    async with stack(database,trace=True) as (app, ai, client, config):
        payload = BODY | {"question":"PRIVATE_MARK 诊断"}
        a,b = await asyncio.gather(client.post(URL,json=payload), client.post(URL+"/stream",json=payload))
        for reply in (a.json(),parse(b)[-1][1]):
            stats = reply["metrics"]
            assert stats["calls"]["chat"]["success"] == reply["data"]["usage"]["modelCalls"] == 3
            assert stats["calls"]["tool"]["success"] == 2
            assert stats["calls"]["embedding"]["attempts"] == 1
            assert stats["amount"] is None and stats["tokens"]["input"]["known"] == 21
            assert stats["tokens"]["output"]["known"] == 0
            assert 0 <= stats["firstEventMs"] <= stats["elapsedMs"]
        ids = [a.json()["requestId"],parse(b)[-1][1]["requestId"]]
        assert ids[0] != ids[1]
        sessions = app.state.trace_sessions
        for key in ids:
            data = (await client.get(PATH+key)).json()["data"]
            assert data["status"]=="COMPLETE" and data["steps"][-1]["stage"]=="finalize"
            assert [s["seq"] for s in data["steps"]] == list(range(1,len(data["steps"])+1))
            assert "PRIVATE_MARK" not in str(data)+caplog.text
            assert "dummy-test" not in str(data)+caplog.text
        async with sessions.begin() as db:
            await db.execute(text("UPDATE diagnosis_trace SET created_at=now()-interval '8 days' WHERE request_id=:id"),
                             {"id":ids[0]})
        trace = Trace(sessions)
        async with trace.record():
            pass
        await trace.save()
        async with sessions() as db:
            assert await db.scalar(text("SELECT count(*) FROM diagnosis_trace"))==2
        assert (await client.get(PATH+ids[0])).status_code==404
        assert (await client.get(PATH+str(trace.id))).json()["data"]["status"]=="INCOMPLETE"
        app.state.trace_sessions = None
        assert (await client.get(PATH+ids[1])).status_code==404

    again = create_app(config)
    async with again.router.lifespan_context(again), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=again),base_url="http://test") as c:
        assert (await c.get(PATH+ids[1])).json()["data"]==data
        assert len(ai.chats)==6


async def test_cancel_and_failure(database,caplog):
    async with stack(database,trace=True) as (app,ai,c,config):
        ai.release.clear()
        async with c.stream("POST",URL+"/stream",json=BODY) as response:
            lines = response.aiter_lines()
            assert await anext(lines)=="event: progress"
            key = json.loads((await anext(lines))[6:])["requestId"]
            await asyncio.wait_for(ai.entered.wait(),3)
            assert app.state.knowledge.engine.pool.checkedout()==0
        try:
            async with asyncio.timeout(3):
                while not (result:=await c.get(PATH+key)).is_success:
                    await asyncio.sleep(.03)
            assert result.json()["data"]["metrics"]["calls"]["chat"]["cancelled"]==1
            assert result.json()["data"]["status"]=="CANCELLED" and len(ai.chats)==1
        finally:
            ai.release.set()
        ai.status = 500
        failed = (await c.post(URL,json=BODY)).json()
        assert (await c.get(PATH+failed["requestId"])).json()["data"]["status"]=="ERROR"
        ai.status = 200
        async with app.state.trace_sessions.begin() as db:
            await db.execute(text("ALTER TABLE diagnosis_trace RENAME TO missing_test_trace"))
        assert (await c.post(URL,json=BODY)).json()["data"]["status"]=="SUPPORTED"
        assert "TRACE_WRITE_FAILED" in caplog.text
