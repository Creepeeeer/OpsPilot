import asyncio
from dataclasses import fields
from unittest.mock import AsyncMock

import pytest

from app.diagnosis.workflow import ModelInput, diagnose
from app.tools.executor import ToolCall
from app.tools.observations import QueueQuery, ServiceQuery
from app.tools.replay import ReplaySource
from evals.offline import offline_model, search_runbook
from evals.replay import QUEUE_QUESTION, run_case


pytestmark = pytest.mark.anyio


async def test_model_boundary_and_exact_history() -> None:
    source = ReplaySource("R01")
    model = AsyncMock(wraps=offline_model)
    search = AsyncMock(wraps=search_runbook)
    state = await diagnose(QUEUE_QUESTION, model=model, search=search,
                           read=source.read, clock=source.clock)
    search.assert_awaited_once_with(QUEUE_QUESTION)
    assert state["steps"] == ("retrieve", "decide", "observe", "decide", "observe", "decide", "finalize")
    assert state["model_calls"] == model.await_count == 3
    assert state["tool_attempts"] == 2
    assert state["report"].status == "SUPPORTED"
    assert state["report"].citations[0].section_path == "排队排障 / 消费环节"
    assert [m.query for m in state["messages"]] == [QueueQuery(), ServiceQuery(service="worker")]
    assert [m.reply.call_id for m in state["messages"]] == ["call-1", "call-2"]
    inputs = [call.args[0] for call in model.await_args_list]
    assert {f.name for f in fields(ModelInput)} == {"question", "documents", "tools", "messages"}
    assert [len(m.messages) for m in inputs] == [0, 1, 2]
    assert all(not call.kwargs and len(call.args) == 1 for call in model.await_args_list)
    assert all(m.question == QUEUE_QUESTION for m in inputs)
    assert set(inputs[0].tools) == {"getQueueStatus", "getServiceStatus", "queryLogs"}
    assert all(doc.source_key == "creepoj-queue" for doc in inputs[0].documents)
    assert all(token not in repr(inputs) for token in ("R01", "caseId", "case_id", "SUPPORTED", "CONSUMPTION_INTERRUPTED"))
    assert "STOPPED" not in repr(inputs[:2])
    assert "STOPPED" in repr(inputs[2])


async def test_concurrent_requests_have_separate_evidence() -> None:
    one, two, three = await asyncio.gather(*(run_case(i) for i in ("R01", "R02", "R03")))
    assert one["observations"]["T1"].data.consumers == 0
    assert two["observations"]["T1"].data.consumers == 1
    assert two["observations"]["T2"].data.dispatcher_enabled is False
    assert two["observations"]["T3"].data.count == 12
    assert two["report"].status == "SUPPORTED"
    assert three["report"].status == "INSUFFICIENT"
    assert three["observations"]["T1"].status == "TIMEOUT"
    assert three["observations"]["T1"].data is None and three["messages"][0].data is None
    assert "consumers=0" not in three["report"].model_dump_json()


@pytest.mark.parametrize("final_answer", [True, False])
async def test_last_model_turn_cannot_run_fifth_tool(final_answer: bool) -> None:
    source = ReplaySource("R01")
    read = AsyncMock(wraps=source.read)

    async def repeat(inputs: ModelInput):
        n = len(inputs.messages)
        if n == 4:
            assert not inputs.tools
            if final_answer:
                return {"claim": "CONSUMPTION_INTERRUPTED", "evidenceIds": ["T1", "T2"]}
        if n == 1:
            return ToolCall(str(n), "getServiceStatus", {"service": "worker"})
        return ToolCall(str(n), "getQueueStatus", {})

    state = await diagnose(QUEUE_QUESTION, model=repeat, search=search_runbook,
                           read=read, clock=source.clock)
    assert (state["model_calls"], state["tool_attempts"], read.await_count) == (5, 4, 2)
    assert state["steps"].count("observe") == 4
    assert [m.reply.evidence_id for m in state["messages"]] == ["T1", "T2", "T1", "T1"]
    assert state["stop_reason"] == ("FINAL" if final_answer else "LIMIT")
    assert state["report"].status == ("SUPPORTED" if final_answer else "INSUFFICIENT")


async def test_repeated_call_and_invalid_claim() -> None:
    source = ReplaySource("R01")
    read = AsyncMock(wraps=source.read)
    model = AsyncMock(side_effect=[ToolCall(str(i), "getQueueStatus", {}) for i in range(5)])
    state = await diagnose(QUEUE_QUESTION, model=model, search=search_runbook,
                           read=read, clock=source.clock)
    assert (state["stop_reason"], state["tool_attempts"], read.await_count) == ("LIMIT", 4, 1)
    model = AsyncMock(return_value={"claim": "CONSUMPTION_INTERRUPTED", "evidenceIds": ["T99"]})
    state = await diagnose(QUEUE_QUESTION, model=model, search=search_runbook,
                           read=read, clock=source.clock)
    assert state["stop_reason"] == "INVALID_EVIDENCE" and not state["report"].evidence_ids
    model.assert_awaited_once()


async def test_cancel_running_graph_and_disconnect() -> None:
    source = ReplaySource("R01")
    started = asyncio.Event()

    async def blocked(query):
        started.set()
        await asyncio.Event().wait()

    model = AsyncMock(wraps=offline_model)
    task = asyncio.create_task(diagnose(QUEUE_QUESTION, model=model, search=search_runbook,
                                        read=blocked, clock=source.clock))
    await asyncio.wait_for(started.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(asyncio.CancelledError):
        await diagnose(QUEUE_QUESTION, model=model, search=search_runbook, read=source.read,
                       clock=source.clock, disconnected=AsyncMock(return_value=True))
    model.assert_awaited_once()
