import asyncio
import json
from contextlib import aclosing
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.diagnosis.report import ObservationSummary
from app.diagnosis.chat import DiagnosisChat, ProtocolError
from app.settings import Settings, resources
from app.knowledge.answers import retrieve
from app.diagnosis.workflow import (
    DependencyUnavailable, DiagnosisData, Model, Retriever, diagnose, diagnosis_data, diagnosis_steps,
)
from app.tools.replay import ReplaySource, public_cases
from app.knowledge.api import router as knowledge_router
from app.knowledge.store import Problem
from sqlalchemy import text
from app.diagnosis.trace import Trace
from sqlalchemy.exc import SQLAlchemyError

router = APIRouter()


class StatusData(BaseModel):
    service: Literal["opspilot"] = "opspilot"
    status: Literal["UP"] = "UP"


class StatusResponse(BaseModel):
    code: Literal["OK"] = "OK"
    message: Literal["ok"] = "ok"
    request_id: UUID = Field(default_factory=uuid4, serialization_alias="requestId")
    data: StatusData = Field(default_factory=StatusData)


@router.get("/api/status")
def status() -> StatusResponse:
    return StatusResponse()


class DiagnosisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    target: Literal["creepoj"]
    question: str = Field(min_length=1, max_length=1000)
    window_minutes: int = Field(default=5, alias="windowMinutes", ge=1, le=15)
    mode: Literal["REPLAY", "LIVE"]
    case_id: str | None = Field(default=None, alias="caseId", pattern=r"^R[0-9]{2}$")

    @model_validator(mode="after")
    def check_mode(self) -> Self:
        if self.mode == "REPLAY" and self.case_id is None:
            raise ValueError("回放需要案例编号")
        if self.mode == "LIVE" and "case_id" in self.model_fields_set:
            raise ValueError("实际观测不接受案例编号")
        return self


class DiagnosisResponse(BaseModel):
    code: Literal["OK"] = "OK"
    message: Literal["ok"] = "ok"
    request_id: UUID = Field(default_factory=uuid4, serialization_alias="requestId")
    metrics: dict
    data: DiagnosisData


def get_model(request: Request = None) -> Model | None:
    chat = getattr(request.app.state, "chat", None) if request else None
    return DiagnosisChat(chat) if chat else None


def get_retriever(request: Request) -> Retriever | None:
    store = getattr(request.app.state, "knowledge", None)
    if not store:
        return None

    async def search(question):
        try:
            return await retrieve(store, question)
        except (Problem, SQLAlchemyError, ProtocolError):
            raise DependencyUnavailable from None

    return search


def _error(status_code: int, code: str, message: str, request_id=None, metrics=None) -> JSONResponse:
    extra = {"metrics":metrics} if metrics else {}
    return JSONResponse(
        {**extra, "code": code, "message": message, "requestId": str(request_id or uuid4()), "data": None},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    return _error(400, "INVALID_REQUEST", "请求参数不合法")


@router.post("/api/diagnoses/stream", response_class=StreamingResponse, response_model=None)
@router.post("/api/diagnoses", response_model=DiagnosisResponse)
async def diagnoses(
    body: DiagnosisRequest,
    request: Request,
    response: Response,
    model: Annotated[Model | None, Depends(get_model)],
    search: Annotated[Retriever | None, Depends(get_retriever)],
) -> DiagnosisResponse | JSONResponse | StreamingResponse:
    if body.mode == "LIVE":
        return _error(503, "DEPENDENCY_UNAVAILABLE", "实际观测未启用")
    assert body.case_id is not None
    try:
        source = ReplaySource(body.case_id)
    except ValueError:
        return _error(404, "NOT_FOUND", "回放编号不存在")
    if model is None or search is None:
        return _error(503, "DEPENDENCY_UNAVAILABLE", "诊断模型或检索器未配置")
    trace = Trace(getattr(request.app.state,"trace_sessions",None), prices=getattr(request.app.state,"prices",None))
    deps = dict(trace=trace, model=model, search=search, read=source.read, clock=source.clock,
                window_minutes=body.window_minutes)
    if request.url.path.endswith("/stream"):
        return EventStream(events(body.case_id, diagnosis_steps(body.question, **deps), trace),
                           media_type="text/event-stream",
                           headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    response.headers["Cache-Control"] = "no-store"
    try:
        state = await diagnose(body.question, **deps, disconnected=request.is_disconnected)
    except DependencyUnavailable:
        return _error(503, "DEPENDENCY_UNAVAILABLE", "上游服务不可用", trace.id, trace.meter.summary(trace.steps))
    trace.meter.event()
    return DiagnosisResponse(request_id=trace.id, metrics=trace.meter.summary(trace.steps), data=diagnosis_data(body.case_id, state))


class EventStream(StreamingResponse):
    async def stream_response(self, send):
        async with aclosing(self.body_iterator):
            await super().stream_response(send)

    async def __call__(self, scope, receive, send):
        # ASGI 2.4 仅靠下一次 send 无法发现模型挂起期间的断连。
        # 只让监听任务读取 receive，结束时同步回收发送任务与图生成器。
        writer = asyncio.create_task(self.stream_response(send))
        listener = asyncio.create_task(self.listen_for_disconnect(receive))
        try:
            await asyncio.wait((writer, listener), return_when=asyncio.FIRST_COMPLETED)
            if writer.done():
                writer.result()
        finally:
            writer.cancel()
            listener.cancel()
            await asyncio.gather(writer, listener, return_exceptions=True)


async def events(case_id: str, steps, trace):

    def event(name: str, **fields) -> str:
        trace.meter.event()
        if name in ("final","error"):
            fields["metrics"] = trace.meter.summary(trace.steps)
        payload = json.dumps({"requestId": str(trace.id), **fields}, ensure_ascii=False)
        return f"event: {name}\ndata: {payload}\n\n"

    published = set()
    try:
        async with aclosing(steps):
            async for state in steps:
                node = state["steps"][-1]
                if node == "retrieve" and state["stop_reason"] == "FINAL":
                    yield event("progress", stage="RETRIEVED", count=len(state["documents"]))
                elif node == "observe":
                    for key, item in state["observations"].items():
                        if key in published:
                            continue
                        published.add(key)
                        summary = ObservationSummary.from_item(key, item)
                        yield event("observation", **summary.model_dump(mode="json", by_alias=True),
                                    arguments=item.query.model_dump(by_alias=True),
                                    elapsedMs=state["observation_ms"])
                elif node == "finalize":
                    data = diagnosis_data(case_id, state).model_dump(mode="json", by_alias=True)
        yield event("final", code="OK", message="ok", data=data)
    except DependencyUnavailable:
        yield event("error", code="DEPENDENCY_UNAVAILABLE", message="上游服务不可用", data=None)
    except Exception:
        # 传输开始后只能发送脱敏错误事件。CancelledError 直接向上传播。
        yield event("error", code="INTERNAL_ERROR", message="诊断执行失败", data=None)


async def unavailable(request, exc):
    meter = getattr(request.state, "meter", None)
    return _error(503, "DEPENDENCY_UNAVAILABLE", "知识库或模型服务不可用",
                  metrics=meter.summary() if meter else None)


def create_app(config: Settings | None = None, *, demo: bool = False) -> FastAPI:
    instance = FastAPI(title="OpsPilot", lifespan=None if demo else resources(config or Settings()))
    instance.add_exception_handler(RequestValidationError, invalid_request)
    instance.include_router(router)
    if not demo:
        instance.include_router(knowledge_router)

        @instance.get("/api/traces/{request_id}")
        async def timeline(request_id: UUID):
            sessions = getattr(instance.state, "trace_sessions", None)
            if sessions:
                async with sessions() as session:
                    data = await session.scalar(text("""
                        SELECT payload FROM diagnosis_trace
                        WHERE request_id=:id AND created_at >= now()-interval '7 days'
                    """), {"id":request_id})
                if data:
                    return JSONResponse({"requestId":str(request_id),"code":"OK","data":data},
                                        headers={"Cache-Control":"no-store"})
            return _error(404, "NOT_FOUND", "轨迹未启用或已过期")

        @instance.get("/api/capabilities")
        async def capabilities(response: Response):
            from app.knowledge.api import ok
            response.headers["Cache-Control"] = "no-store"
            kb = getattr(instance.state, "knowledge", None)
            chat = bool(getattr(instance.state, "chat", None))
            return ok(dict(mode="KNOWLEDGE", readable=bool(kb), embedding=bool(kb and kb.embed),
                           chat=chat, replay=bool(kb and chat), **public_cases()))

        instance.add_exception_handler(Problem, lambda req, exc: _error(exc.status, exc.code, exc.message))
        instance.add_exception_handler(DependencyUnavailable, unavailable)
        instance.add_exception_handler(SQLAlchemyError, unavailable)
        instance.add_exception_handler(ProtocolError, lambda req, exc: _error(502, "PROTOCOL_ERROR", "上游响应格式无效"))
    return instance


app = create_app()


if __name__ == "__main__":
    import argparse
    import uvicorn
    from app.knowledge.store import initialize

    parser = argparse.ArgumentParser()
    parser.add_argument("--init", action="store_true")
    parser.add_argument("--ui", action="store_true")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args()
    ordinary = create_app(Settings.from_env())
    if args.ui and not args.init:
        from evals.ui import mount_ui
        mount_ui(ordinary)

    async def run():
        if args.init:
            async with ordinary.router.lifespan_context(ordinary):
                store = getattr(ordinary.state, "knowledge", None)
                if not store or not store.embed:
                    raise SystemExit("请先配置独立库和向量服务")
                await initialize(store.engine, store.embed)
                print("知识库已初始化")
        else:
            await uvicorn.Server(uvicorn.Config(ordinary, host="127.0.0.1", port=args.port)).serve()

    # Windows 的 psycopg 异步连接需要 SelectorEventLoop。
    asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
