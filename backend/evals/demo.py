"""显式启动的本地演示，普通入口不加载此模块。"""
import argparse
import asyncio
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.main import DiagnosisRequest, _error, create_app, get_model, get_retriever
from evals.offline import QUESTIONS, citation, load_runbook, offline_model, search_runbook
from app.retrieval.ranking import bm25, tokenize
from app.tools.replay import LOG_WINDOWS


class ManualQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, alias="topK", ge=1, le=10)


class UnsupportedQuestion(ValueError):
    pass


def demo_model(body: DiagnosisRequest):
    if not any(term in body.question.lower() for term in
               ("排队", "队列", "queued", "投递", "消费", "沙箱", "日志", "worker")):
        raise UnsupportedQuestion
    return offline_model


def create_demo() -> FastAPI:
    instance = create_app(demo=True)
    instance.dependency_overrides[get_model] = demo_model
    instance.dependency_overrides[get_retriever] = lambda: search_runbook

    @instance.exception_handler(UnsupportedQuestion)
    async def unsupported(request: Request, exc: UnsupportedQuestion):
        return _error(400, "INVALID_REQUEST", "模型替身仅支持排队、沙箱和日志回放问题")

    @instance.get("/api/demo")
    async def capabilities(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"code": "OK", "message": "ok", "requestId": str(uuid4()), "data": {
            "mode": "REPLAY", "model": "OFFLINE_STUB",
            "logWindows": LOG_WINDOWS,
            "cases": [{"caseId": key, "question": value} for key, value in QUESTIONS.items()],
        }}

    @instance.post("/api/demo/retrieval")
    async def retrieval(body: ManualQuery, response: Response):
        response.headers["Cache-Control"] = "no-store"
        chunks, index, _ = await asyncio.to_thread(load_runbook)
        details = {}
        hits = bm25(index, body.query, details=details)[:body.top_k]
        results = [
            {**citation(chunks[i], rank).model_dump(by_alias=True), "score": score, "parts": details[i]}
            for rank, (i, score) in enumerate(hits, 1)]
        return {"code": "OK", "message": "ok", "requestId": str(uuid4()), "data": {
            "terms": list(dict.fromkeys(tokenize(body.query))), "results": results}}

    return instance


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--ui", action="store_true", help="同端口提供 Vue 演示工作台")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口必须为 1～65535")
    demo = create_demo()
    if args.ui:
        from evals.ui import mount_ui
        mount_ui(demo)
        print(f"OpsPilot · 离线替身 + 回放 · http://127.0.0.1:{args.port}/", flush=True)
    uvicorn.run(demo, host="127.0.0.1", port=args.port)
