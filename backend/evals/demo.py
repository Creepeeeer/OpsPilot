"""显式启动的本地演示，普通入口不加载此模块。"""
import argparse
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, Request, Response

from app.main import DiagnosisRequest, _error, create_app, get_model, get_retriever
from evals.offline import QUESTIONS, offline_model, search_runbook
from app.tools.replay import LOG_WINDOWS


class UnsupportedQuestion(ValueError):
    pass


def demo_model(body: DiagnosisRequest):
    if not any(term in body.question.lower() for term in
               ("排队", "队列", "queued", "投递", "消费", "沙箱", "日志", "worker")):
        raise UnsupportedQuestion
    return offline_model


def create_demo() -> FastAPI:
    instance = create_app()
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

    return instance


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8091)
    uvicorn.run(create_demo(), host="127.0.0.1", port=parser.parse_args().port)
