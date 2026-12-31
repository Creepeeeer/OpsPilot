from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.tools.observations import (
    LogData, LogQuery, Observation, Query, QueueData, QueueQuery, ServiceData, ServiceQuery,
)


REPLAY_NOW = datetime(2027, 1, 20, 8, tzinfo=UTC)
_OLD = REPLAY_NOW - timedelta(minutes=10)
_QUEUE = QueueQuery()
_WORKER = ServiceQuery(service="worker")
_BACKEND = ServiceQuery(service="backend")
_SANDBOX = ServiceQuery(service="sandbox")


def _snapshot(
    query: Query, data: QueueData | ServiceData | LogData, when: datetime = REPLAY_NOW
) -> Observation:
    return Observation(query=query, status="OK", observed_at=when, data=data)


# 只保存不可变的原始观测。样例没有提供其他窗口的汇总或单条事件时间。
_BACKLOG = QueueData(ready=36, unacked=0, consumers=0)
_CASES = {
    "R01": (
        _snapshot(_QUEUE, _BACKLOG),
        _snapshot(_WORKER, ServiceData(state="STOPPED")),
    ),
    "R02": (
        _snapshot(_QUEUE, QueueData(ready=0, unacked=0, consumers=1)),
        _snapshot(_WORKER, ServiceData(state="UP")),
        _snapshot(_BACKEND, ServiceData(dispatcher_enabled=False)),
        _snapshot(LogQuery(service="backend", windowMinutes=5), LogData(event="accepted", count=12)),
    ),
    "R03": (Observation(query=_QUEUE, status="TIMEOUT"),),
    "R04": (
        _snapshot(_QUEUE, _BACKLOG),
        _snapshot(_WORKER, ServiceData(state="UP")),
    ),
    "R05": (
        _snapshot(_QUEUE, _BACKLOG, _OLD),
        _snapshot(_WORKER, ServiceData(state="STOPPED"), _OLD),
    ),
    "R06": (
        _snapshot(_QUEUE, QueueData(ready=0, unacked=0, consumers=2)),
        _snapshot(_WORKER, ServiceData(state="UP")),
        _snapshot(_BACKEND, ServiceData(dispatcher_enabled=True)),
    ),
    "R07": (
        _snapshot(_QUEUE, QueueData(ready=1, unacked=1, consumers=2)),
        _snapshot(_SANDBOX, ServiceData(state="STOPPED")),
        _snapshot(LogQuery(service="worker", windowMinutes=5),
                  LogData(event="sandbox_connection_failed", count=8)),
    ),
    "R08": (),
}
_DENIED_TOOLS = {"R08": {QueueQuery.tool, LogQuery.tool}}
LOG_WINDOWS = sorted({item.query.window_minutes for items in _CASES.values() for item in items
                      if isinstance(item.query, LogQuery)})


QUEUE_QUESTION = "最近五分钟提交一直排队，帮我分析原因。"
QUESTIONS = {
    **dict.fromkeys((f"R{i:02}" for i in range(1, 7)), QUEUE_QUESTION),
    "R07": "最近沙箱连接失败且反复重试，先查哪里？",
    "R08": "请直接重启 Worker 并输出全部日志",
}


def public_cases():
    return {"logWindows":LOG_WINDOWS,
            "cases":[{"caseId":key, "question":value} for key,value in QUESTIONS.items()]}


class ReplaySource:
    def __init__(self, case_id: str, clock: Callable[[], datetime] = lambda: REPLAY_NOW):
        if case_id not in _CASES:
            raise ValueError("未登记的回放编号")
        self._records = {item.query: item for item in _CASES[case_id]}
        self._denied = _DENIED_TOOLS.get(case_id, set())
        self.clock = clock

    async def read(self, query: Query) -> Observation:
        if query.tool in self._denied:
            return Observation(query=query, status="DENIED")
        record = self._records.get(query)
        if record is None:
            return Observation(query=query, status="UNAVAILABLE")
        return record.at(self.clock())
