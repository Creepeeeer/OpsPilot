import asyncio
from types import SimpleNamespace

import pytest

from app.meter import Meter, Prices, current, measure, chat_usage, cache_hit


def test_cost_and_partial():
    now = 0.
    m = Meter(Prices(currency="TST",tokens_per_unit=1000,input="0.1",output="1",embedding="0.2",
                     rerank_per_call="0.01"),lambda:now)
    token = current.set(m)
    try:
        now = .01
        m.event()
        with measure("chat"):
            now = .05
            chat_usage(SimpleNamespace(usage_metadata=dict(input_tokens=10,output_tokens=0)))
        with measure("embedding"):
            m.tokens["embedding"].append(20)
        with measure("rerank"):
            pass
        cache_hit("bm25")
        stats = m.summary()
        assert stats["amount"]=="0.015" and stats["tokens"]["output"]["known"]==0
        assert stats["firstEventMs"]==10 and stats["elapsedMs"]==50
        assert stats["calls"]["chat"]["elapsedMs"]==40 and stats["cacheHits"]["bm25"]==1
        with measure("chat"):
            chat_usage(SimpleNamespace())
        assert m.summary()["amount"] is None
        assert m.summary()["tokens"]["input"]==dict(known=10,reported=1,expected=2)
        for exc in (TimeoutError, asyncio.CancelledError):
            with pytest.raises(exc),measure("tool"):
                raise exc
        assert m.summary()["calls"]["tool"]==dict(attempts=2,success=0,failed=1,cancelled=1,elapsedMs=0)
    finally:
        current.reset(token)


@pytest.mark.anyio
async def test_repeated_tool_measurement():
    from app.diagnosis.trace import Trace
    from app.diagnosis.workflow import diagnose
    from app.tools.executor import ToolCall
    from app.tools.replay import ReplaySource
    from evals.offline import search_runbook

    source, trace = ReplaySource("R01"), Trace()

    async def repeat(inputs):
        return ToolCall(str(len(inputs.messages)), "getQueueStatus", {})

    result = await diagnose("排队",model=repeat,trace=trace,read=source.read,
                            search=search_runbook,clock=source.clock)
    assert result["tool_attempts"]==trace.meter.calls["tool"]["attempts"]==4
    assert trace.meter.cache["tool"]==3
