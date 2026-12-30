import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.diagnosis.chat import DiagnosisChat, estimate, request_parts
from app.diagnosis.workflow import diagnose, diagnosis_data
from app.main import get_model
from app.tools.replay import ReplaySource
from evals.demo import create_demo
from tests.test_chat import chat_stub, inputs
from tests.test_chat_graph import answer, call
from tests.test_demo import BODY, URL
from tests.test_stream import STREAM, parse


async def execute(model, docs=()):
    source = ReplaySource("R01")
    return await diagnose(inputs().question, search=AsyncMock(return_value=list(docs)),
                          read=source.read, clock=source.clock, model=model)


@pytest.mark.anyio
async def test_exact_limit_and_trimmed_reference():
    base = inputs()
    first, = base.documents
    docs = [first, first.model_copy(update={"id": "D2"}),
            first.model_copy(update={"id": "D3", "excerpt": "长" * 5000})]
    chat = chat_stub(return_value=answer(refs=["D2"]))
    size = estimate(*request_parts(base))
    model = DiagnosisChat(chat, limit=size + 10, reserve=10)
    request = model.prepare(replace(base, documents=tuple(docs)))
    assert request.documents == [first] and request.after == size < request.before
    print(request.before, request.after, [d.id for d in request.documents])
    state = await execute(model, docs)
    assert state["stop_reason"] == "INVALID_EVIDENCE" and state["model_calls"] == 1
    assert state["documents"] == [first]
    minimum = estimate(*request_parts(replace(base, documents=())))
    state = await execute(DiagnosisChat(chat, limit=minimum + 9, reserve=10))
    assert state["model_calls"] == 0 and state["stop_reason"] == "LIMIT"
    chat.ainvoke.assert_awaited_once()


@pytest.mark.anyio
async def test_history_not_split():
    chat = chat_stub(return_value=AIMessage(content="", tool_calls=[call("a")]))
    state = await execute(DiagnosisChat(chat, count=lambda messages, tools: len(messages),
                                        limit=4, reserve=1))
    assert state["model_calls"] == 1 and state["stop_reason"] == "LIMIT"
    assert state["report"].evidence_ids == ["T1"]
    chat.ainvoke.assert_awaited_once()


def two_turn(second):
    first = AIMessage(content="", tool_calls=[call("a")],
                      usage_metadata={"input_tokens": 10, "output_tokens": 0, "total_tokens": 10})
    return DiagnosisChat(chat_stub(side_effect=[first, second]))


def test_sync_and_stream_usage():
    demo = create_demo()
    last = answer().model_copy(update={"usage_metadata": {
        "input_tokens": 17, "output_tokens": 4, "total_tokens": 21}})
    demo.dependency_overrides[get_model] = lambda: two_turn(last)
    with TestClient(demo) as client:
        sync = client.post(URL, json=BODY).json()["data"]
        final = parse(client.post(STREAM, json=BODY))[-1][1]["data"]
    for result in [sync, final]:
        usage = result["usage"]
        assert (usage["modelCalls"], usage["inputTokens"], usage["outputTokens"]) == (2, 27, 4)


@pytest.mark.anyio
async def test_isolated_partial_and_failed_usage():
    def partial(**fields):
        return answer().model_copy(update={"response_metadata": {"token_usage": fields}})

    states = await asyncio.gather(*(execute(two_turn(last)) for last in [
        partial(input_tokens=1), partial(completion_tokens=0), TimeoutError(), answer()]))
    for state, expected in zip(states, [(11, None), (None, 0), (None, None), (None, None)], strict=True):
        for _ in range(2):
            usage = diagnosis_data("R01", state).usage
            assert (usage.input_tokens, usage.output_tokens) == expected
