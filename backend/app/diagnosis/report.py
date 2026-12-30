from collections.abc import Mapping, Sequence
from datetime import datetime
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from app.tools.executor import summarize
from app.tools.observations import (
    LogData, LogQuery, Observation, QueueData, QueueQuery, ServiceData, ServiceQuery, Status,
)


type StopReason = Literal["FINAL", "MISSING_EVIDENCE", "INVALID_EVIDENCE", "TIMEOUT", "LIMIT"]
type Claim = Literal["CONSUMPTION_INTERRUPTED", "DISPATCHER_DISABLED", "SANDBOX_UNAVAILABLE", "INSUFFICIENT"]
_OUTPUT = ConfigDict(alias_generator=to_camel, validate_by_name=True, extra="forbid")


class Candidate(BaseModel):
    # 模型只选主张和引用。结论、摘录与数值不能由模型补写。
    model_config = ConfigDict(extra="forbid", strict=True)
    claim: Claim
    evidence_ids: list[str] = Field(alias="evidenceIds")


class Citation(BaseModel):
    model_config = _OUTPUT
    id: str = Field(pattern=r"^D[1-9][0-9]*$")
    document_id: str
    revision: int
    chunk_id: str
    source_key: str
    title: str | None = Field(default=None, exclude_if=lambda value: value is None)
    section_path: str
    excerpt: str


class ObservationSummary(BaseModel):
    model_config = _OUTPUT
    id: str = Field(pattern=r"^T[1-9][0-9]*$")
    tool: str
    status: Status
    observed_at: datetime | None
    time_basis: Literal["SOURCE", "LOCAL_READ"] | None = Field(default=None, exclude_if=lambda v: v is None)
    summary: str

    @classmethod
    def from_item(cls, key: str, item: Observation) -> "ObservationSummary":
        return cls(id=key, tool=item.query.tool, status=item.status, observed_at=item.observed_at,
                   time_basis=item.time_basis if item.observed_at else None, summary=summarize(item))


class VerifiedReport(BaseModel):
    model_config = _OUTPUT
    status: Literal["SUPPORTED", "INSUFFICIENT"]
    stop_reason: StopReason
    conclusion: str
    evidence_ids: list[str]
    citations: list[Citation]
    observations: list[ObservationSummary]
    unknowns: list[str]
    next_checks: list[str]


def _fact(item: Observation) -> str | None:
    if item.status != "OK":
        return None
    query, data = item.query, item.data
    if isinstance(data, QueueData):
        if data.ready is not None and data.ready > 0 and data.consumers == 0:
            return "backlog_without_consumers"
        if data.ready == data.unacked == 0 and data.consumers is not None and data.consumers > 0:
            return "empty_with_consumers"
    elif isinstance(query, ServiceQuery) and isinstance(data, ServiceData):
        if query.service == "backend" and data.dispatcher_enabled is False:
            return "dispatcher_off"
        if data.state is not None:
            return f"{query.service}:{data.state}"
    elif isinstance(query, LogQuery) and isinstance(data, LogData):
        if data.count is not None and data.count > 0:
            return f"{query.service}:{data.event}"
    return None


def _supports(claim: Claim, cited: Sequence[Observation]) -> bool:
    # 需要完整的事实组合。集合中多出的无关事实或 None 也不能作为有效引用。
    facts = {_fact(item) for item in cited}
    if claim == "CONSUMPTION_INTERRUPTED":
        return facts == {"backlog_without_consumers", "worker:STOPPED"}
    if claim == "DISPATCHER_DISABLED":
        facts.discard("worker:UP")  # Worker 在线是辅助信息，不能替代受理记录。
        return facts == {"empty_with_consumers", "dispatcher_off", "backend:accepted"}
    if claim == "SANDBOX_UNAVAILABLE":
        return facts == {"sandbox:STOPPED", "worker:sandbox_connection_failed"}
    return False


def _conflict(a: Observation, b: Observation) -> bool:
    if a.query == b.query:
        return a.data != b.data
    # 同一截止时刻，同一事件的小窗口计数不能超过大窗口。
    if (isinstance(a.query, LogQuery) and isinstance(b.query, LogQuery)
            and isinstance(a.data, LogData) and isinstance(b.data, LogData)
            and a.query.service == b.query.service and a.data.event == b.data.event
            and a.observed_at == b.observed_at
            and a.data.count is not None and b.data.count is not None):
        return (a.query.window_minutes - b.query.window_minutes) * (a.data.count - b.data.count) < 0
    return False


_SUPPORTED = {
    "CONSUMPTION_INTERRUPTED": (
        "队列积压且当前无消费者，Worker 已停止，消费中断。",
        "Worker 停止原因尚未确认。", "核对 Worker 退出事件与连接记录。",
    ),
    "DISPATCHER_DISABLED": (
        "有新任务受理记录，队列为空且存在消费者。投递器关闭，优先排查投递环节。",
        "具体任务是否投递尚未确认。", "核对同一任务的受理、投递与重试记录。",
    ),
    "SANDBOX_UNAVAILABLE": (
        "沙箱服务已停止，Worker 有连接失败记录，当前沙箱不可用。",
        "尚无依据判断选手程序是否有误。", "核对沙箱服务退出事件和连接记录。",
    ),
}


def _insufficient(
    items: Sequence[Observation], conflict: bool
) -> tuple[str, str, str]:
    statuses = {item.status for item in items}
    if conflict:
        return "观测不一致，无法确认当前故障。", "同一查询的结果冲突。", "重新获取同一时刻的观测。"
    if "DENIED" in statuses:
        return "仅支持授权的只读查询，禁止写操作和输出原始日志。", "观测权限不足。", "核对只读授权范围。"
    if "STALE" in statuses:
        return "观测过旧，无法确认当前状态。", "缺少新鲜观测。", "重新查询队列和服务状态。"
    for item in items:
        if isinstance(item.query, QueueQuery):
            if item.status != "OK":
                return "队列状态未知。", "没有可用的队列观测。", "核对队列监控可用性。"
            if isinstance(item.data, QueueData) and item.data.consumers == 0:
                return "当前队列无消费者，原因未确认。", "消费连接和开关状态未知。", "核对 Worker 连接和消费开关。"
            if _fact(item) == "empty_with_consumers":
                return ("队列为空且存在消费者，无法确认具体任务的去向。",
                        "缺少任务级关联记录。", "核对同一任务的受理、投递和领取记录。")
    return "现有证据不足以确认故障原因。", "缺少可核实的关联证据。", "核对任务受理、投递与消费记录。"


_TOPICS = {
    "CONSUMPTION_INTERRUPTED": ("消费者", "消费连接", "消费开关", "consumer"),
    "DISPATCHER_DISABLED": ("投递器", "派发", "dispatcher"),
    "SANDBOX_UNAVAILABLE": ("沙箱", "sandbox"),
}


def finalize(
    candidate: object,
    documents: Sequence[Citation],
    observations: Mapping[str, Observation],
    *,
    now: datetime,
    stop_reason: StopReason = "FINAL",
) -> VerifiedReport:
    """只从本次请求的证据表解析引用。终审不调用工具或模型。"""
    docs = {doc.id: doc for doc in documents}
    items = {key: item.at(now) for key, item in observations.items()}
    summaries = [
        ObservationSummary.from_item(key, item)
        for key, item in items.items()
    ]
    # 候选可能只挑有利的证据。检查冲突时必须看全部新鲜观测。
    fresh = [item for item in items.values() if item.status == "OK"]
    conflict = any(_conflict(a, b) for a, b in combinations(fresh, 2))

    if stop_reason == "FINAL":
        try:
            proposal = Candidate.model_validate(candidate)
        except ValidationError:
            stop_reason = "MISSING_EVIDENCE" if candidate is None else "INVALID_EVIDENCE"
        else:
            refs = list(dict.fromkeys(proposal.evidence_ids))
            cited = [items[key] for key in refs if key in items]
            if conflict or any(key not in docs and key not in items for key in refs):
                stop_reason = "INVALID_EVIDENCE"
            elif proposal.claim == "INSUFFICIENT":
                stop_reason = "MISSING_EVIDENCE"
            elif _supports(proposal.claim, cited):
                conclusion, unknown, check = _SUPPORTED[proposal.claim]
                # 工具事实独立成立。正文缺少对应主题时不列作支撑，词面匹配仍需人工核对因果。
                topics = _TOPICS[proposal.claim]
                refs = [key for key in refs if key in items or
                        any(t in docs[key].excerpt.lower() for t in topics)]
                return VerifiedReport(
                    status="SUPPORTED", stop_reason="FINAL", conclusion=conclusion,
                    evidence_ids=refs, citations=[docs[key] for key in refs if key in docs],
                    observations=summaries, unknowns=[unknown], next_checks=[check],
                )
            else:
                stop_reason = "INVALID_EVIDENCE"

    # 核验未通过时只保留程序确认的观测摘要，不沿用候选的结论或引用。
    conclusion, unknown, check = _insufficient(list(items.values()), conflict)
    return VerifiedReport(
        status="INSUFFICIENT", stop_reason=stop_reason, conclusion=conclusion,
        evidence_ids=[key for key, item in items.items() if item.status == "OK" and not conflict],
        citations=[], observations=summaries, unknowns=[unknown], next_checks=[check],
    )
