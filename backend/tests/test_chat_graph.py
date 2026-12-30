import json
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from app.diagnosis.chat import DiagnosisChat
from app.diagnosis.workflow import diagnose
from app.tools.replay import ReplaySource
from evals.offline import QUEUE_QUESTION, search_runbook
from tests.test_chat import chat_stub

pytestmark = pytest.mark.anyio


def call(key, name="getQueueStatus", **args):
    return {"id": key, "name": name, "args": args}


def answer(claim="INSUFFICIENT", refs=()):
    return AIMessage(content=json.dumps({"claim": claim, "evidenceIds": refs}))


async def choose(messages):
    request = json.loads(messages[1].content)
    assert "排队" in request["question"]
    history = [json.loads(m.content) for m in messages if m.type == "tool"]
    key = f"q{len(history) + 1}"
    if not history:
        return AIMessage(content="", tool_calls=[call(key)])
    last = history[-1]
    if last["status"] != "OK":
        return answer()
    text = last["summary"]
    if "consumers=" in text:
        service = "worker" if "consumers=0" in text else "backend"
        return AIMessage(content="", tool_calls=[call(key, "getServiceStatus", service=service)])
    if "dispatcherEnabled=false" in text:
        return AIMessage(content="", tool_calls=[call(key, "queryLogs", service="backend", windowMinutes=5)])
    if "worker=STOPPED" in text:
        claim, anchor = "CONSUMPTION_INTERRUPTED", "消费者为零"
    elif "accepted=" in text:
        claim, anchor = "DISPATCHER_DISABLED", "投递器开关"
    else:
        return answer()
    doc = next(d for d in request["documents"] if anchor in d["excerpt"])
    return answer(claim, [doc["id"], *(item["id"] for item in history)])


async def run(chat, case="R01"):
    source = ReplaySource(case)
    read = AsyncMock(wraps=source.read)
    state = await diagnose(QUEUE_QUESTION, read=read, search=search_runbook,
                           model=DiagnosisChat(chat), clock=source.clock)
    assert state["model_calls"] == chat.ainvoke.await_count
    return state, read.await_count


@pytest.mark.parametrize("case", ["R01", "R02", "R03"])
async def test_protocol_roundtrip(case):
    chat = chat_stub(side_effect=choose)
    state, accesses = await run(chat, case)
    from evals.checks import evaluate
    assert all(evaluate(case, state).values())
    assert accesses == state["tool_attempts"]
    assert chat.bind_tools.call_count == state["model_calls"] == accesses + 1
    for i, invocation in enumerate(chat.ainvoke.await_args_list):
        messages, = invocation.args
        roles = [m.type for m in messages]
        assert roles == ["system", "human"] + ["ai", "tool"] * i
        assert "caseId" not in repr(messages) and case not in repr(messages)
        pairs = []
        for n in range(i):
            tool = messages[2 + 2*n].tool_calls[0]
            assert tool["id"] == messages[3 + 2*n].tool_call_id == f"q{n+1}"
            pairs.append((tool["name"], tool["id"]))
    print(case, roles, pairs, state["model_calls"], state["tool_attempts"])


@pytest.mark.parametrize("calls,attempts", [
    ([call(None)], 0), ([call("x"), call("x")], 0), ([call("x", "restart")], 1),
    ([call("x"), call("y")], 2),
])
async def test_unsafe_pairing_stops(calls, attempts):
    chat = chat_stub(return_value=AIMessage(content="", tool_calls=calls))
    state, reads = await run(chat)
    assert reads == 0 and state["tool_attempts"] == attempts
    assert state["stop_reason"] == "INVALID_EVIDENCE"
    chat.ainvoke.assert_awaited_once()


async def test_duplicate_id_across_turns():
    state, reads = await run(chat_stub(return_value=AIMessage(content="", tool_calls=[call("same")])))
    assert reads == state["tool_attempts"] == 1 and state["stop_reason"] == "INVALID_EVIDENCE"


async def test_denied_arguments_not_replayed_or_executed():
    chat = chat_stub(side_effect=[
        AIMessage(content="", tool_calls=[call("a", url="PRIVATE_RESTART")]),
        answer("INSUFFICIENT", ["T99"]),
    ])
    state, reads = await run(chat)
    assert reads == 0 and state["tool_attempts"] == 1
    messages, = chat.ainvoke.await_args.args
    assert "PRIVATE_RESTART" not in repr(messages) and messages[-2].tool_calls[0]["args"] == {}
    assert "DENIED" in messages[-1].content and messages[-1].tool_call_id == "a"
    assert state["stop_reason"] == "INVALID_EVIDENCE"


@pytest.mark.parametrize("extra", [True, False])
async def test_no_fifth_tool(extra):
    calls = [AIMessage(content="", tool_calls=[call(str(i))]) for i in range(5)]
    chat = chat_stub(side_effect=calls[:4] + [calls[4] if extra else answer()])
    state, reads = await run(chat)
    assert (reads, state["tool_attempts"], state["model_calls"]) == (1, 4, 5)
    assert chat.bind_tools.call_count == 4
    assert state["stop_reason"] == ("LIMIT" if extra else "MISSING_EVIDENCE")
    assert len(chat.ainvoke.await_args.args[0]) == 10
