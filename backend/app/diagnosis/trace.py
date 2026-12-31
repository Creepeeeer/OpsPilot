"""每次执行只保留白名单元数据，终止时一次短事务写入。"""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

from sqlalchemy import text

from app.meter import Meter, current
from app.tools.observations import LogQuery, QueueQuery, ServiceQuery

TOOLS = {cls.tool for cls in (LogQuery, QueueQuery, ServiceQuery)}


class Trace:
    def __init__(self, sessions=None, clock=perf_counter, prices=None):
        self.meter = Meter(prices, clock)
        self.id = uuid4()
        self.sessions = sessions
        self.clock = clock
        self.start = self.last = clock()
        self.steps = []
        self.status = "INCOMPLETE"
        self.reason = None

    def step(self, state):
        stage = state["steps"][-1]
        if stage not in {"retrieve","decide","observe","finalize"}:
            return
        row = dict(seq=len(self.steps)+1, stage=stage, elapsedMs=round(1000*(self.clock()-self.last)),
                   modelCalls=state["model_calls"], toolAttempts=state["tool_attempts"])
        if stage == "observe":
            item = state["messages"][-1]
            if item.requested_tool in TOOLS:
                row["tool"] = item.requested_tool
            row["status"] = item.reply.status
        elif stage == "retrieve":
            row["revisions"] = [d.revision for d in state["documents"]]
        self.steps.append(row)
        if stage == "finalize":
            self.reason = state["stop_reason"]
            self.status = "TIMEOUT" if self.reason=="TIMEOUT" else "COMPLETE"

    @asynccontextmanager
    async def record(self):
        token = current.set(self.meter)
        try:
            yield
        except (asyncio.CancelledError, GeneratorExit):
            self.status = "CANCELLED"
            raise
        except Exception:
            self.status = "ERROR"
            raise
        finally:
            current.reset(token)
            if self.sessions:
                try:
                    async with asyncio.timeout(.75):
                        await self.save()
                except Exception:
                    logging.getLogger(__name__).warning("TRACE_WRITE_FAILED %s", self.id)

    async def save(self):
        data = dict(status=self.status, stopReason=self.reason, steps=self.steps, metrics=self.meter.summary(self.steps))
        async with self.sessions.begin() as session:
            # 串行化保留上限的检查，主键保证重复写入不产生第二个终态。
            await session.execute(text("LOCK TABLE diagnosis_trace IN SHARE ROW EXCLUSIVE MODE"))
            await session.execute(text("""
                INSERT INTO diagnosis_trace(request_id,payload) VALUES (:id,CAST(:data AS jsonb))
                ON CONFLICT DO NOTHING
            """),{"id":self.id,"data":json.dumps(data)})
            await session.execute(text("""
                DELETE FROM diagnosis_trace WHERE created_at < now()-interval '7 days'
                OR request_id IN (SELECT request_id FROM diagnosis_trace
                                  ORDER BY created_at DESC,request_id OFFSET 200)
            """))
