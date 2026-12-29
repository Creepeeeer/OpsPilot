from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.diagnosis.report import finalize
from app.tools.observations import Observation, ServiceData
from app.tools.replay import REPLAY_NOW, ReplaySource
from evals.comparison import PLAN, fixed, manual_only, run
from evals.offline import QUEUE_QUESTION, offline_model
from evals.replay import run_case

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("case,change", [
    ("R01", "worker"), ("R02", "switch"), ("R01", "timeout"), ("R01", "old"),
    ("R02", "missing"), ("R02", "swap"),
])
async def test_one_change(case, change):
    original = await run_case(case)
    before = original["report"]
    assert before.status == "SUPPORTED"
    items = original["observations"].copy()
    queue = items["T1"]
    if change == "worker":
        items["T2"] = items["T2"].model_copy(update={"data": ServiceData(state="UP")})
    elif change == "switch":
        items["T2"] = items["T2"].model_copy(update={"data": ServiceData(dispatcher_enabled=True)})
    elif change == "timeout":
        items["T1"] = Observation(query=queue.query, status="TIMEOUT")
    elif change == "old":
        items["T1"] = queue.model_copy(update={"observed_at": REPLAY_NOW - timedelta(seconds=61)})
    elif change == "missing":
        del items["T3"]
    else:
        items["T2"], items["T3"] = items["T3"], items["T2"]

    after = finalize(original["candidate"], original["documents"], items, now=REPLAY_NOW)
    print(change, before.conclusion, "=>", after.conclusion, after.stop_reason, after.evidence_ids)
    if change == "swap":
        assert after.conclusion == before.conclusion and after.status == "SUPPORTED"
        assert after.evidence_ids == before.evidence_ids
        for new, prior in [(1, 2), (2, 1)]:
            assert after.observations[new].id == f"T{new + 1}"
            assert after.observations[new].summary == before.observations[prior].summary
        return
    assert after.status == "INSUFFICIENT" and after.stop_reason == "INVALID_EVIDENCE"
    assert after.conclusion != before.conclusion and not after.citations
    if change in ("old", "timeout"):
        assert "T1" not in after.evidence_ids
        assert after.observations[0].summary == ("STALE" if change == "old" else "TIMEOUT")
        assert ("过旧" if change == "old" else "未知") in after.conclusion
    if change == "missing":
        assert "T3" not in after.evidence_ids


async def test_repeated_claim_rejected_and_inputs_isolated():
    original = await run_case("R01")

    async def repeat(inputs):
        if len(inputs.messages) == 2:
            return original["candidate"]
        return await offline_model(inputs)

    spy = AsyncMock(wraps=repeat)
    state, count = await run(ReplaySource("R04"), QUEUE_QUESTION, spy)
    assert count == 2 and state["stop_reason"] == "INVALID_EVIDENCE"
    assert state["report"].status == "INSUFFICIENT"
    for i, call in enumerate(spy.await_args_list):
        inputs, = call.args
        assert set(vars(inputs)) == {"question", "documents", "tools", "messages"}
        assert inputs.messages == state["messages"][:i]
        assert not any(x in repr(inputs) for x in (
            "caseId", "R01", "R04", "CONSUMPTION_INTERRUPTED", "dispatcherEnabled=false",
            "worker=STOPPED", "accepted=12", original["report"].conclusion,
        ))


async def test_same_manual_different_costs():
    rows = [await run(ReplaySource("R02"), QUEUE_QUESTION, m)
            for m in (manual_only, fixed, offline_model)]
    assert [count for _, count in rows] == [0, 4, 3]
    a, b, c = [state for state, _ in rows]
    assert a["documents"] == b["documents"] == c["documents"]
    assert tuple(o.query for o in b["observations"].values()) == PLAN
    assert a["report"].status == "INSUFFICIENT"
    assert b["report"].conclusion == c["report"].conclusion
    assert b["report"].status == c["report"].status == "SUPPORTED"
