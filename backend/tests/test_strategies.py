import asyncio
from unittest.mock import AsyncMock

import pytest

from evals.retrieval import Question, QUESTIONS, corpus
from evals.strategies import evaluate, rewrite

pytestmark = pytest.mark.anyio


async def test_guard():
    text = "Worker HTTP_502 未超时 30 秒 不能重启 服务掉线"
    assert (await rewrite(text))[0].startswith(text+" ")
    for wrong in ["",None,42,text,"Worker 掉线",["a","b"]]:
        assert (await rewrite(text, AsyncMock(return_value=wrong)))[0] == text
    assert await rewrite(text, lambda _:asyncio.sleep(10),.01) == (text,"超时")


async def test_rank_regressions():
    qs = [QUESTIONS["held"][1], Question("登录推送","合成干扰材料 / 令牌恢复","登录错误","synthetic"),
          QUESTIONS["held"][-1]]
    for mode,expected in [("bm25",[None,1]),("expanded",[1,3]),("fusion",[None,1])]:
        results = await evaluate(corpus(600),qs,mode)
        assert [v.evidence for v in results[:2]] == expected
        assert results[2].reason == "无答案"
