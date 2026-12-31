import asyncio
from app.diagnosis.trace import Trace
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, aclosing
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter
from typing import Literal, TypedDict

from langgraph.errors import NodeCancelledError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.diagnosis.chat import DependencyUnavailable, DiagnosisChat, ProtocolError, parse_reply
from app.diagnosis.report import Candidate, Citation, StopReason, VerifiedReport, finalize
from app.tools.executor import ToolCall, ToolExecutor, ToolReply
from app.tools.observations import (
    LogData, LogQuery, Observation, Query, QueueData, QueueQuery, ServiceData, ServiceQuery,
)


@dataclass(frozen=True)
class ToolMessage:
    reply: ToolReply
    query: Query | None
    data: QueueData | ServiceData | LogData | None
    requested_tool: str | None = None


@dataclass(frozen=True)
class ModelInput:
    question: str
    documents: tuple[Citation, ...]
    tools: dict[str, dict]
    messages: tuple[ToolMessage, ...]


type Decision = ToolCall | tuple[ToolCall, ...] | Candidate | dict[str, object]
type Model = Callable[[ModelInput], Awaitable[Decision]]
type Retriever = Callable[[str], Awaitable[list[Citation]]]


class DiagnosisState(TypedDict, total=False):
    question: str
    documents: list[Citation]
    observations: dict[str, Observation]
    messages: tuple[ToolMessage, ...]
    pending: tuple[ToolCall, ...]
    candidate: object
    model_calls: int
    tool_attempts: int
    deadline: float
    stop_reason: StopReason
    report: VerifiedReport
    steps: tuple[str, ...]
    elapsed_ms: int
    observation_ms: int
    input_tokens: int | None
    output_tokens: int | None


class Usage(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)
    model_calls: int
    tool_attempts: int
    elapsed_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class DiagnosisData(VerifiedReport):
    mode: Literal["REPLAY"] = "REPLAY"
    case_id: str
    usage: Usage


def diagnosis_data(case_id: str, state: DiagnosisState) -> DiagnosisData:
    """只在图执行结束后附上回放标签和用量，HTTP 与离线评测共用。"""
    return DiagnosisData(
        **state["report"].model_dump(), case_id=case_id,
        usage=Usage(model_calls=state["model_calls"], tool_attempts=state["tool_attempts"],
                    elapsed_ms=state["elapsed_ms"], input_tokens=state.get("input_tokens"),
                    output_tokens=state.get("output_tokens")),
    )


@dataclass(frozen=True)
class _Context:
    model: Model
    search: Retriever
    executor: ToolExecutor
    clock: Callable[[], datetime]
    window: int
    disconnected: Callable[[], Awaitable[bool]] | None

    async def check_connection(self) -> None:
        if self.disconnected and await self.disconnected():
            raise asyncio.CancelledError


async def retrieve(state: DiagnosisState, runtime: Runtime[_Context]) -> dict:
    ctx = runtime.context
    await ctx.check_connection()
    try:
        async with asyncio.timeout(ctx.executor.remaining()):
            documents = await ctx.search(state["question"])
    except TimeoutError:
        return {"steps": ("retrieve",), "stop_reason": "TIMEOUT"}
    except OSError:
        raise DependencyUnavailable from None
    return {"steps": ("retrieve",), "documents": documents}


# 静态参数定义随模块加载生成。每次深拷贝后再设置窗口，避免替身或并发请求改写模板。
_TOOL_SCHEMAS = {q.tool: q.model_json_schema() for q in (QueueQuery, ServiceQuery, LogQuery)}


def _model_input(state: DiagnosisState, window: int) -> ModelInput:
    # 显式组装可见字段，不向模型传入图状态、回放源或调用方标签。
    tools = {}
    if state["tool_attempts"] < ToolExecutor.MAX_ATTEMPTS:
        tools = deepcopy(_TOOL_SCHEMAS)
        tools[LogQuery.tool]["properties"]["windowMinutes"]["maximum"] = window
    return ModelInput(
        state["question"], tuple(doc.model_copy() for doc in state["documents"]),
        tools, state["messages"],
    )


async def decide(state: DiagnosisState, runtime: Runtime[_Context]) -> dict:
    ctx = runtime.context
    await ctx.check_connection()
    executor = ctx.executor
    inputs = _model_input(state, ctx.window)
    request = None
    if isinstance(ctx.model, DiagnosisChat):
        request = ctx.model.prepare(inputs)
        if request is None:
            return {"stop_reason": "LIMIT"}
    if not executor.begin_model_call():
        return {"stop_reason": "LIMIT" if executor.remaining() else "TIMEOUT"}
    update = {"model_calls": executor.model_calls, "steps": (*state["steps"], "decide")}
    try:
        async with asyncio.timeout(executor.remaining()):
            if request is None:
                result = await ctx.model(inputs)
            else:
                # 只有本次展示的文档可进入终审。每次实际调用只在这个节点计一次。
                update.update(documents=request.documents, input_tokens=None, output_tokens=None)
                reply = await ctx.model.invoke(request)
                usage = getattr(reply, "usage_metadata", None) or getattr(reply, "response_metadata", {}).get("token_usage")
                if not isinstance(usage, dict):
                    usage = {}
                for key, alias in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
                    previous = state.get(key, 0)
                    value = usage.get(key, usage.get(alias))
                    if previous is not None and type(value) is int and value >= 0:
                        update[key] = previous + value
                result = parse_reply(reply, {m.reply.call_id for m in inputs.messages})
    except ProtocolError:
        return {**update, "stop_reason": "INVALID_EVIDENCE"}
    except TimeoutError:
        return {**update, "stop_reason": "TIMEOUT"}
    except (OSError, DependencyUnavailable):
        if state["observations"]:
            return {**update, "stop_reason": "MISSING_EVIDENCE"}
        raise DependencyUnavailable from None
    if not executor.remaining():
        return {**update, "stop_reason": "TIMEOUT"}
    if isinstance(result, ToolCall):
        result = (result,)
    if isinstance(result, (tuple, list)):
        if not result or not all(isinstance(call, ToolCall) for call in result):
            return {**update, "stop_reason": "INVALID_EVIDENCE"}
        # 第四次尝试后仍可生成最终报告，但不能再进入 observe。
        if executor.tool_attempts >= executor.MAX_ATTEMPTS:
            return {**update, "stop_reason": "LIMIT"}
        return {**update, "pending": tuple(result)}
    return {**update, "candidate": result, "pending": ()}


async def observe(state: DiagnosisState, runtime: Runtime[_Context]) -> dict:
    ctx = runtime.context
    await ctx.check_connection()
    executor = ctx.executor
    start = perf_counter()
    replies = await executor.execute(*state["pending"])
    messages = []
    for call, reply in zip(state["pending"], replies, strict=True):
        item = executor.evidence.get(reply.evidence_id) if reply.evidence_id else None
        messages.append(ToolMessage(
            reply, item.query if item else None,
            item.data if item and item.status == "OK" else None,
            call.name if isinstance(call.name, str) and call.name in _TOOL_SCHEMAS else None,
        ))
    reason = replies[-1].reason or "FINAL"
    # 并行请求已整体拒绝并计次。不能拼造串行历史，也不回传未知工具名。
    if isinstance(ctx.model, DiagnosisChat) and reason == "FINAL" and (
        len(messages) != 1 or messages[0].requested_tool is None
    ):
        reason = "INVALID_EVIDENCE"
    # LangGraph 默认覆盖字段。只在这里追加新回执，证据按编号取完整快照。
    return {
        "steps": (*state["steps"], "observe"), "pending": (),
        "messages": (*state["messages"], *messages),
        "observations": dict(executor.evidence), "tool_attempts": executor.tool_attempts,
        "observation_ms": round((perf_counter() - start) * 1000),
        "stop_reason": reason,
    }


async def finish(state: DiagnosisState, runtime: Runtime[_Context]) -> dict:
    ctx = runtime.context
    reason = state["stop_reason"] if ctx.executor.remaining() else "TIMEOUT"
    report = finalize(state.get("candidate"), state["documents"], state["observations"],
                      now=ctx.clock(), stop_reason=reason)
    return {"steps": (*state["steps"], "finalize"), "report": report,
            "stop_reason": report.stop_reason}


def _next_decision(state: DiagnosisState) -> str:
    return "decide" if state["stop_reason"] == "FINAL" else "finalize"


def _compile():
    graph = StateGraph(DiagnosisState, context_schema=_Context)
    graph.add_node("retrieve", retrieve)
    graph.add_node("decide", decide)
    graph.add_node("observe", observe)
    graph.add_node("finalize", finish)
    graph.add_edge(START, "retrieve")
    graph.add_conditional_edges("retrieve", _next_decision, ["decide", "finalize"])
    graph.add_conditional_edges("decide", lambda s: "observe" if s["pending"] else "finalize",
                                ["observe", "finalize"])
    graph.add_conditional_edges("observe", _next_decision, ["decide", "finalize"])
    graph.add_edge("finalize", END)
    return graph.compile()


_GRAPH = _compile()


async def diagnosis_steps(
    question: str, *, model: Model, search: Retriever,
    read: Callable[[Query], Awaitable[Observation]], clock: Callable[[], datetime],
    trace: Trace | None = None,
    window_minutes: int = 5, disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[DiagnosisState]:
    trace = trace or Trace()
    start = perf_counter()
    executor = ToolExecutor(read, clock=clock, window_minutes=window_minutes)
    ctx = _Context(model, search, executor, clock, window_minutes, disconnected)
    initial: DiagnosisState = {
        "question": question, "documents": [], "observations": {}, "messages": (),
        "pending": (), "model_calls": 0, "tool_attempts": 0,
        "deadline": executor.deadline, "stop_reason": "FINAL",
    }
    # 回放和本地诊断都不向外部追踪服务上传状态。
    async with trace.record(), AsyncExitStack() as stack:
        stack.enter_context(tracing_context(enabled=False, parent=False))
        try:
            # 直接迭代同一次图执行。慢消费者在 yield 处自然形成背压。
            stream = _GRAPH.astream(initial, context=ctx, stream_mode="values",
                                    config={"recursion_limit": 16})
            async with aclosing(stream):
                async for state in stream:
                    if state.get("steps"):
                        trace.step(state)
                        yield {**state, "elapsed_ms": round((perf_counter() - start) * 1000)}
                        trace.last = trace.clock()
        except NodeCancelledError as exc:
            # LangGraph 将节点主动报告的断连包装为节点错误，调用方仍需收到取消。
            raise asyncio.CancelledError from exc


async def diagnose(question: str, **dependencies) -> DiagnosisState:
    async for state in diagnosis_steps(question, **dependencies):
        if "report" in state:
            result = state
    return result
