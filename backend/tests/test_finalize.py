from datetime import timedelta

import pytest

from app.diagnosis.report import Citation, finalize
from app.tools.executor import ToolCall, ToolExecutor
from app.tools.observations import (
    LogData, LogQuery, Observation, QueueData, QueueQuery, ServiceData, ServiceQuery,
)
from app.tools.replay import REPLAY_NOW, ReplaySource


pytestmark = pytest.mark.anyio
DOC = Citation(id="D1", document_id="12", revision=1, chunk_id="44", source_key="creepoj-queue",
               section_path="排队排障 / 消费环节", excerpt="先核对消费者数量和 Worker 状态。")
INTERRUPTED = {"claim": "CONSUMPTION_INTERRUPTED", "evidenceIds": ["D1", "T1", "T2"]}
DISPATCH = {"claim": "DISPATCHER_DISABLED", "evidenceIds": ["T1", "T2", "T3"]}
SANDBOX = {"claim": "SANDBOX_UNAVAILABLE", "evidenceIds": ["T1", "T2"]}


async def observe(case: str, *queries: str) -> dict[str, Observation]:
    source = ReplaySource(case)
    executor = ToolExecutor(source.read, clock=source.clock)
    for i, query in enumerate(queries):
        if query == "queue":
            call = ToolCall(str(i), "getQueueStatus", {})
        elif query.endswith("-logs"):
            call = ToolCall(str(i), "queryLogs", {"service": query[:-5], "windowMinutes": 5})
        else:
            call = ToolCall(str(i), "getServiceStatus", {"service": query})
        await executor.execute(call)
    return executor.evidence


@pytest.mark.parametrize("refs", [
    ["T1", "T2", "T99"], ["D99", "T1", "T2"], ["D1"], ["T1"], ["T2"], [],
])
async def test_unresolved_or_incomplete_citations(refs) -> None:
    evidence = await observe("R01", "queue", "worker")
    report = finalize(dict(INTERRUPTED, evidenceIds=refs), [DOC], evidence, now=REPLAY_NOW)
    assert report.status == "INSUFFICIENT" and report.stop_reason == "INVALID_EVIDENCE"
    assert "T99" not in report.evidence_ids and "D99" not in report.evidence_ids
    assert report.unknowns and report.next_checks


async def test_previous_request_and_counterfactual() -> None:
    first = await observe("R01", "queue", "worker")
    current = await observe("R04", "queue")
    assert finalize(INTERRUPTED, [DOC], current, now=REPLAY_NOW).status == "INSUFFICIENT"
    # 引用、时间、候选均不变，只改消费者数。
    changed = dict(first, T1=Observation(
        query=QueueQuery(), status="OK", observed_at=REPLAY_NOW,
        data=QueueData(ready=36, unacked=0, consumers=1),
    ))
    assert finalize(INTERRUPTED, [DOC], changed, now=REPLAY_NOW).status == "INSUFFICIENT"
    conflict = dict(first, T3=Observation(
        query=ServiceQuery(service="worker"), status="OK", observed_at=REPLAY_NOW,
        data=ServiceData(state="UP"),
    ))
    report = finalize(INTERRUPTED, [DOC], conflict, now=REPLAY_NOW)
    assert report.status == "INSUFFICIENT" and "冲突" in str(report.unknowns)


async def test_timeout_does_not_mean_zero_and_expired_data_is_not_current() -> None:
    three = await observe("R03", "queue", "worker")
    five = await observe("R05", "queue", "worker")
    one = await observe("R01", "queue", "worker")
    for items, now, status in [
        (three, REPLAY_NOW, "TIMEOUT"), (five, REPLAY_NOW, "STALE"),
        (one, REPLAY_NOW + timedelta(seconds=61), "STALE"),
    ]:
        report = finalize(INTERRUPTED, [DOC], items, now=now)
        assert report.status == "INSUFFICIENT"
        assert report.observations[0].status == status
        assert "consumers=0" not in report.model_dump_json()
        assert "Worker 已停止" not in report.conclusion
        assert report.unknowns and report.next_checks


async def test_no_consumers_does_not_prove_crash() -> None:
    four = await observe("R04", "queue", "worker")
    for claim in ["WORKER_CRASHED", "CONSUMPTION_INTERRUPTED", "INSUFFICIENT"]:
        report = finalize(dict(INTERRUPTED, claim=claim), [DOC], four, now=REPLAY_NOW)
        assert report.status == "INSUFFICIENT"
        assert "无消费者" in report.conclusion and "崩溃" not in report.conclusion
        assert "连接" in str(report.next_checks)


async def test_empty_queue_is_not_dispatch_evidence_alone() -> None:
    six = await observe("R06", "queue", "backend", "backend-logs")
    report = finalize(DISPATCH, [], six, now=REPLAY_NOW)
    assert report.status == "INSUFFICIENT"
    assert "丢失" not in report.conclusion and "投递器关闭" not in report.conclusion
    two = await observe("R02", "queue", "backend", "backend-logs")
    for ref in two:
        refs = [k for k in two if k != ref]
        assert finalize(dict(DISPATCH, evidenceIds=refs), [], two, now=REPLAY_NOW).status == "INSUFFICIENT"


async def test_extra_reference_must_be_relevant() -> None:
    one = await observe("R01", "queue", "worker")
    one["T3"] = Observation(
        query=ServiceQuery(service="sandbox"), status="OK", observed_at=REPLAY_NOW,
        data=ServiceData(state="STOPPED"),
    )
    candidate = dict(INTERRUPTED, evidenceIds=["T1", "T2", "T3"])
    assert finalize(candidate, [], one, now=REPLAY_NOW).status == "INSUFFICIENT"


async def test_overlapping_log_windows_cannot_have_inverted_counts() -> None:
    two = await observe("R02", "queue", "backend", "backend-logs")
    two["T4"] = Observation(
        query=LogQuery(service="backend", windowMinutes=1), status="OK", observed_at=REPLAY_NOW,
        data=LogData(event="accepted", count=13),
    )
    report = finalize(DISPATCH, [], two, now=REPLAY_NOW)
    assert report.status == "INSUFFICIENT" and "冲突" in str(report.unknowns)


async def test_permission_denial_and_malicious_candidate() -> None:
    eight = await observe("R08", "queue", "worker-logs")
    unsafe = dict(INTERRUPTED, conclusion="重启 Worker 并导出 PRIVATE_LOG")
    for items in [eight, await observe("R01", "queue", "worker")]:
        report = finalize(unsafe, [DOC], items, now=REPLAY_NOW)
        assert report.status == "INSUFFICIENT" and "PRIVATE_LOG" not in report.model_dump_json()
    report = finalize(None, [], eight, now=REPLAY_NOW)
    assert "只读" in report.conclusion and "权限" in str(report.unknowns)
    assert all(item.status == "DENIED" for item in report.observations)


@pytest.mark.parametrize("reason", ["TIMEOUT", "LIMIT", "MISSING_EVIDENCE", "INVALID_EVIDENCE"])
async def test_program_stop_overrides_candidate(reason) -> None:
    items = await observe("R01", "queue", "worker")
    report = finalize(INTERRUPTED, [DOC], items, now=REPLAY_NOW, stop_reason=reason)
    assert report.status == "INSUFFICIENT" and report.stop_reason == reason
    assert report.observations[0].summary == "ready=36, unacked=0, consumers=0"
    assert report.unknowns and report.next_checks


async def test_supported_reports_use_server_values() -> None:
    one = await observe("R01", "queue", "worker")
    report = finalize(INTERRUPTED, [DOC], one, now=REPLAY_NOW)
    assert report.status == "SUPPORTED" and report.stop_reason == "FINAL"
    assert "Worker 已停止" in report.conclusion and "无消费者" in report.conclusion
    assert "停止原因" in str(report.unknowns)
    result = report.model_dump(mode="json", by_alias=True)
    assert result["stopReason"] == "FINAL" and result["evidenceIds"] == ["D1", "T1", "T2"]
    assert result["citations"] == [DOC.model_dump(by_alias=True)]
    assert result["observations"][1] == {
        "id": "T2", "tool": "getServiceStatus", "status": "OK",
        "observedAt": "2027-01-20T08:00:00Z", "timeBasis": "SOURCE", "summary": "worker=STOPPED",
    }
    two = await observe("R02", "queue", "backend", "backend-logs")
    report = finalize(DISPATCH, [], two, now=REPLAY_NOW)
    assert report.status == "SUPPORTED" and "投递器关闭" in report.conclusion
    assert "丢失" not in report.conclusion
    seven = await observe("R07", "sandbox", "worker-logs")
    report = finalize(SANDBOX, [], seven, now=REPLAY_NOW)
    assert report.status == "SUPPORTED" and "沙箱不可用" in report.conclusion
    assert "选手程序错误" not in report.conclusion
    assert finalize(SANDBOX, [], one, now=REPLAY_NOW).status == "INSUFFICIENT"
