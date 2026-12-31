import asyncio
from dataclasses import replace

import pytest

from app.compatible import client, Embeddings
from app.diagnosis.chat import DependencyUnavailable
from app.knowledge.search import query_vector, remaining_time
from app.meter import current, Meter
from tests.local_ai import local_ai

pytestmark = pytest.mark.anyio


async def test_bounded_retry():
    async with local_ai() as (ai,url), client(url,"") as http:
        encoder = Embeddings(http,"test",3,retry_reads=True)
        meter = Meter()
        token = current.set(meter)
        try:
            ai.embedding_status = [503]
            assert await query_vector(encoder,"queue")
            assert ai.batches==[1,1] and meter.calls["embedding"]["failed"]==1
            for obj, errors in [(encoder,[429,503]),(encoder,[401]),(encoder,[400]),
                                (replace(encoder,retry_reads=False),[503])]:
                before = len(ai.batches)
                ai.embedding_status = errors.copy()
                with pytest.raises(DependencyUnavailable):
                    await query_vector(obj,"queue")
                assert len(ai.batches)-before==len(errors)
            assert meter.calls["embedding"]["attempts"]==7
        finally:
            current.reset(token)


async def test_cancel_backoff_and_read_timeout():
    async with local_ai() as (ai,url), client(url,"") as http:
        encoder = Embeddings(http,"test",3,retry_reads=True)
        entered = asyncio.Event()
        async def pause(delay):
            assert delay==.05
            entered.set()
            await asyncio.Future()
        ai.embedding_status = [503]
        task = asyncio.create_task(query_vector(encoder,"queue",pause))
        await asyncio.wait_for(entered.wait(),2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(ai.batches)==1
        left = 1.
        async def advance(delay):
            nonlocal left
            left = 0.
        ai.embedding_status = [503]
        token = remaining_time.set(lambda:left)
        try:
            for _ in range(2):
                with pytest.raises(DependencyUnavailable):
                    await query_vector(encoder,"queue",advance)
            assert len(ai.batches)==2
        finally:
            remaining_time.reset(token)
        ai.embedding_gate = asyncio.Event()
        http.timeout = .25
        try:
            with pytest.raises(DependencyUnavailable):
                await query_vector(encoder,"queue")
            assert len(ai.batches)==3
        finally:
            ai.embedding_gate.set()
        http.timeout = 2
        assert await query_vector(encoder,"ok") and len(ai.batches)==4
