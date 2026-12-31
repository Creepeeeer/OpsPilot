import asyncio
from unittest.mock import AsyncMock

import pytest

from app.knowledge.search import rescore
from evals.layers import compare

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("rows", [[], [0,0], [-1,0], [0,2], [0], [0,1,2]])
async def test_bad_response(rows):
    fake = AsyncMock(return_value=[dict(index=i, score=1.) for i in rows])
    assert await rescore(fake, "q", ["a","b"]) is None
    fake.return_value = [dict(index=0, score=float("inf"))]
    assert await rescore(fake, "q", ["a"]) is None


async def test_bounds_and_cancel(capsys):
    async def reverse(query, documents):
        assert len(documents)<=20 and all(len(d)<=600 for d in documents)
        return [dict(index=i,score=0.) for i in reversed(range(len(documents)))]

    scores = await rescore(reverse, "q", ["a"*601]*21)
    assert [s.index for s in scores] == list(range(20))
    await compare(["held"],600,"bm25",reranker=reverse)
    out = capsys.readouterr().out
    assert "模拟精排" in out and out.count("卡了半天谁来收回任务 原始 None")==2
    entered = asyncio.Event()

    async def block(**kwargs):
        entered.set()
        await asyncio.Future()

    assert await rescore(block,"q",[]) == [] and not entered.is_set()
    assert await rescore(block,"q",["a"],.01) is None
    entered.clear()
    task = asyncio.create_task(rescore(block,"q",["a"]))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
