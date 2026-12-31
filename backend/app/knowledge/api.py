import re
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, Path, Query, Request, Response, UploadFile

from app.meter import Meter, current
from app.diagnosis.chat import DependencyUnavailable
from app.knowledge.store import Knowledge, Problem
from app.knowledge.search import Search, search
from app.knowledge.answers import Question, answer, retrieve as citations

router = APIRouter()
MAX_BYTES = 1024 * 1024


async def knowledge(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    store = getattr(request.app.state, "knowledge", None)
    if store is None:
        raise DependencyUnavailable
    # FastAPI 先退出依赖再映射异常，错误响应仍需展示本次请求的尝试次数。
    request.state.meter = Meter(getattr(request.app.state, "prices", None))
    token = current.set(request.state.meter)
    try:
        yield store
    finally:
        current.reset(token)


Store = Annotated[Knowledge, Depends(knowledge)]


def ok(data):
    meter = current.get()
    extra = {"metrics":meter.summary()} if meter else {}
    return {**extra, "code": "OK", "message": "ok", "requestId": str(uuid4()), "data": data}


@router.post("/api/answers")
async def ask(store: Store, body: Question, request: Request):
    # 历史仅参与本轮召回，不拼进模型指令、回答或证据。
    if re.fullmatch(r"(?:那|这|它|然后|为什么|个|怎么办|呢|吗|[ ？！?。])+", body.question):
        return ok({"status":"INSUFFICIENT","answer":"请补充具体对象和故障条件。","citations":[]})
    docs = await citations(store, body.query)
    return ok(await answer(body.question, docs, getattr(request.app.state, "chat", None), subject=body.subject))


@router.post("/api/retrieval/search")
async def retrieve(store: Store, body: Search):
    return ok(await search(store, body))


@router.post("/api/documents")
async def upload(store: Store, file: UploadFile,
                 source_key: Annotated[str, Form(alias="sourceKey", pattern=r"^[a-z0-9][a-z0-9._-]{0,127}$")],
                 title: Annotated[str, Form()],
                 doc_id: Annotated[int | None, Form(alias="documentId", ge=1, le=2**63-1)] = None,
                 revision: Annotated[int | None, Form(alias="expectedRevision", ge=1, le=2**31-1)] = None):
    if (doc_id is None) != (revision is None):
        raise Problem(400, "INVALID_REQUEST", "覆盖时需同时提供文档 ID 和版本")
    title = title.strip()
    if not 1 <= len(title) <= 200 or "\0" in title:
        raise Problem(400, "INVALID_REQUEST", "标题无效")
    name = (file.filename or "").lower()
    if not name.endswith((".md", ".txt")):
        raise Problem(415, "UNSUPPORTED_TYPE", "仅支持 Markdown 或 TXT")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise Problem(413, "FILE_TOO_LARGE", "文件不能超过 1 MiB")
    return ok(await store.put(source_key, title, raw, name.endswith(".md"),
                              (str(doc_id), revision) if doc_id else None))


@router.get("/api/documents")
async def documents(store: Store, page: Annotated[int, Query(ge=1, le=2**31-1)] = 1,
                    size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20):
    return ok(await store.documents(page, size))


@router.delete("/api/documents/{doc_id}")
async def remove(store: Store, doc_id: Annotated[int, Path(ge=1, le=2**63-1)],
                 revision: Annotated[int, Query(ge=1, le=2**31-1)]):
    return ok(await store.delete(doc_id, revision))
