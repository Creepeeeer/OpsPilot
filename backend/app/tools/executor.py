import asyncio
import time
from collections.abc import Awaitable, Callable, Set
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import ValidationError

from app.meter import measure, cache_hit, current
from app.tools.observations import (
    LogData, LogQuery, Observation, Query, QueueData, QueueQuery, ServiceData, ServiceQuery, Status,
)


_TOOLS = {query.tool: query for query in (QueueQuery, ServiceQuery, LogQuery)}


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: object


@dataclass(frozen=True)
class ToolReply:
    call_id: str
    status: Status
    summary: str
    evidence_id: str | None = None
    reason: Literal["TIMEOUT", "LIMIT"] | None = None


def summarize(item: Observation) -> str:
    """只拼装可公开的字段，不输出工具原文、异常详情或过时值。"""
    if item.status != "OK":
        return item.status
    data = item.data
    if isinstance(data, QueueData):
        return ", ".join(
            f"{name}={value if value is not None else '未知'}"
            for name, value in (("ready", data.ready), ("unacked", data.unacked),
                                ("consumers", data.consumers))
        )
    if isinstance(data, ServiceData) and isinstance(item.query, ServiceQuery):
        parts = [f"{item.query.service}={data.state or '未知'}"]
        if data.dispatcher_enabled is not None:
            parts.append(f"dispatcherEnabled={str(data.dispatcher_enabled).lower()}")
        return ", ".join(parts)
    if isinstance(data, LogData) and isinstance(item.query, LogQuery):
        count = data.count if data.count is not None else "未知"
        return f"{item.query.service} {item.query.window_minutes}min {data.event}={count}"
    raise ValueError("观测与工具不匹配")


class ToolExecutor:
    """一次诊断一个执行器。调用预算用单调时钟，观测时效用数据源的 UTC 时钟。"""

    MAX_ATTEMPTS = 4
    MAX_MODEL_CALLS = 5
    TOOL_SECONDS = 3.0

    def __init__(
        self,
        read: Callable[[Query], Awaitable[Observation]],
        *,
        clock: Callable[[], datetime],
        window_minutes: int = 5,
        allowed_tools: Set[str] = frozenset(_TOOLS),
        monotonic: Callable[[], float] = time.monotonic,
    ):
        if not 1 <= window_minutes <= 15:
            raise ValueError("日志窗口应为 1～15 分钟")
        self._read = read
        self._clock = clock
        self._monotonic = monotonic
        self.deadline = monotonic() + 30
        self._window = window_minutes
        self._allowed = frozenset(allowed_tools)
        self._cache: dict[Query, str] = {}
        self.evidence: dict[str, Observation] = {}
        self.tool_attempts = 0
        self.model_calls = 0
        self._cancelled = False
        self._busy = False

    def remaining(self) -> float:
        return max(0.0, self.deadline - self._monotonic())

    def begin_model_call(self) -> bool:
        """仅由实际发起模型调用的位置扣减，第四次工具尝试后仍可生成报告。"""
        if self._cancelled or self.model_calls >= self.MAX_MODEL_CALLS or not self.remaining():
            return False
        self.model_calls += 1
        return True

    async def execute(self, *calls: ToolCall) -> list[ToolReply]:
        if self._cancelled:
            raise asyncio.CancelledError
        replies = []
        for call in calls:
            if not self.remaining():
                replies.append(ToolReply(call.call_id, "TIMEOUT", "总时限已到", reason="TIMEOUT"))
            elif self.tool_attempts >= self.MAX_ATTEMPTS:
                replies.append(ToolReply(call.call_id, "DENIED", "工具次数已耗尽", reason="LIMIT"))
            else:
                # 批量、非法和重复请求同样计次，每个调用 ID 都有对应回执。
                self.tool_attempts += 1
                with measure("tool"):
                    if len(calls) != 1 or self._busy:
                        replies.append(ToolReply(call.call_id, "DENIED", "每轮只允许一次查询"))
                    else:
                        replies.append(await self._execute_one(call))
                if replies[-1].status != "OK" and (meter := current.get()):
                    meter.calls["tool"]["success"] -= 1
                    meter.calls["tool"]["failed"] += 1
        return replies

    async def _execute_one(self, call: ToolCall) -> ToolReply:
        model = _TOOLS.get(call.name) if isinstance(call.name, str) else None
        if model is None or call.name not in self._allowed or not isinstance(call.arguments, dict):
            return ToolReply(call.call_id, "DENIED", "未授权的工具或参数")
        try:
            query = model.model_validate(call.arguments)
        except ValidationError:
            return ToolReply(call.call_id, "DENIED", "工具参数非法")
        if isinstance(query, LogQuery) and query.window_minutes > self._window:
            return ToolReply(call.call_id, "DENIED", "超出本次诊断窗口")

        # 冻结后的参数模型按类型和字段值比较，JSON 字段顺序不影响去重。
        key = self._cache.get(query)
        if key is None:
            started = self._monotonic()
            deadline = min(started + self.TOOL_SECONDS, self.deadline)
            if started >= deadline:
                return ToolReply(call.call_id, "TIMEOUT", "总时限已到", reason="TIMEOUT")
            self._busy = True
            try:
                async with asyncio.timeout(deadline - started):
                    item = await self._read(query)
                if item.query != query:
                    raise ValueError("数据源返回了其他查询的观测")
                # 数据源可能在事件循环调度超时回调之前返回迟到的结果。
                if self._monotonic() >= deadline:
                    item = Observation(query=query, status="TIMEOUT")
            except asyncio.CancelledError:
                self._cancelled = True
                raise
            except TimeoutError:
                item = Observation(query=query, status="TIMEOUT")
            except PermissionError:
                item = Observation(query=query, status="DENIED")
            except OSError:
                item = Observation(query=query, status="UNAVAILABLE")
            finally:
                self._busy = False
            key = f"T{len(self.evidence) + 1}"
            self._cache[query] = key
            self.evidence[key] = item
        else:
            cache_hit("tool")
        item = self.evidence[key].at(self._clock())
        self.evidence[key] = item
        reason = "TIMEOUT" if not self.remaining() else None
        return ToolReply(call.call_id, item.status, summarize(item), key, reason)
