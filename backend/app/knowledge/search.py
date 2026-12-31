import asyncio
import json
from contextvars import ContextVar
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import text

from app.meter import measure, cache_hit
from app.diagnosis.chat import DependencyUnavailable, ProtocolError, TemporaryUnavailable
from app.knowledge.store import Knowledge, Problem, vectors
from app.retrieval.ranking import bm25, build_bm25, rrf


class Search(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=1000)
    strategy: Literal["VECTOR", "BM25", "HYBRID"] = "HYBRID"
    top_k: int = Field(default=5, ge=1, le=10, alias="topK")
    rerank: bool = False
    allow_fallback: bool = Field(default=False, alias="allowKeywordFallback")


_SELECT = """
    SELECT c.id,c.document_id,d.revision,d.source_key,d.title,c.section_path,c.body
    FROM knowledge_chunk c JOIN knowledge_document d ON d.id=c.document_id
"""


async def nearest(session, vector):
    return (await session.execute(text(_SELECT + """
        ORDER BY c.embedding <=> CAST(:v AS vector), c.id LIMIT 20
    """), {"v": json.dumps(vector)})).all()


def build(corpus):
    texts = {r.id: f"{r.section_path} {r.body}" for r in corpus}
    return ({r.id:r for r in corpus}, build_bm25(texts), sum(map(len, texts.values())))


async def index_for(store, session):
    # OID 隔离 schema，分词规则变更时同步更新版本。写入和代次递增在同一事务。
    oid, version = (await session.execute(text(
        "SELECT tableoid,version FROM knowledge_generation WHERE singleton"
    ))).one()
    key = (oid, "bigram-v1", version)
    async with store.index_lock:
        cached = store.cached_index
        if store.cache_limit and cached and cached[0] == key:
            cache_hit("bm25")
            return cached[1]
        if key in store.index_tasks:
            return store.index_tasks[key]
        corpus = (await session.execute(text(_SELECT))).all()
        await session.close()
        task = asyncio.create_task(asyncio.to_thread(build, corpus))
        store.index_tasks[key] = task

    def finish(done):
        store.index_tasks.pop(key, None)
        if done.cancelled() or done.exception():
            return
        current = store.cached_index
        if current and current[0][:2] == key[:2] and current[0][2] > version:
            return
        if store.cache_limit and done.result()[2] <= store.cache_limit:
            store.cached_index = (key, done)

    task.add_done_callback(finish)
    return task


def combine(query: Search, nearby, snapshot) -> list[dict]:
    rows, index, _ = snapshot or ({r.id:r for r in nearby}, None, 0)
    vrank = {r.id: n for n, r in enumerate(nearby, 1)}
    keywords = bm25(index, query.query)[:20] if index else []
    krank = {i: n for n, (i, _) in enumerate(keywords, 1)}
    scores = dict(rrf(vrank, krank)) if query.strategy == "HYBRID" else {}
    order = scores if query.strategy == "HYBRID" else vrank if query.strategy == "VECTOR" else krank
    hits = []
    for n, i in enumerate(list(order)[:20 if query.rerank else query.top_k], 1):
        r = rows[i]
        hits.append(dict(id=f"D{n}", documentId=str(r.document_id), revision=r.revision, title=r.title,
                         chunkId=str(i), sourceKey=r.source_key, sectionPath=r.section_path, excerpt=r.body,
                         vectorRank=vrank.get(i), keywordRank=krank.get(i), rrfScore=scores.get(i),
                         rerankScore=None))
    return hits


class Score(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    index: int
    score: float


async def rescore(reranker, query: str, documents: list[str], timeout=2.0):
    if not documents:
        return []
    try:
        with measure("rerank"):
            async with asyncio.timeout(timeout):
                raw = await reranker(query=query, documents=[s[:600] for s in documents[:20]])
            scores = TypeAdapter(list[Score]).validate_python(raw, strict=True)
            if sorted(s.index for s in scores) != list(range(min(len(documents), 20))):
                raise ValueError("精排编号不完整")
        # 先恢复原始名次，再稳定降序，避免服务端乱序改变平分项。
        return sorted(sorted(scores, key=lambda s:s.index), key=lambda s:-s.score)
    except (ValueError, OSError, DependencyUnavailable, ProtocolError):
        return None


remaining_time = ContextVar("remaining_time", default=None)


async def query_vector(encoder, query: str, sleep=asyncio.sleep):
    from app.compatible import Embeddings

    # 只重试显式启用的回环向量读取，写入和聊天共用的底层 HTTP 不重放。
    allowed = (isinstance(encoder, Embeddings) and encoder.retry_reads
               and encoder.http.base_url.host in ("127.0.0.1","::1"))
    remaining = remaining_time.get()
    budget = min(20., remaining()) if remaining else 20.
    if budget <= 0:
        raise DependencyUnavailable
    loop = asyncio.get_running_loop()
    deadline = loop.time()+budget
    try:
        async with asyncio.timeout_at(deadline):
            try:
                return (await vectors(encoder,[query]))[0]
            except TemporaryUnavailable:
                if not allowed or deadline-loop.time() <= .05:
                    raise
                await sleep(.05)
                if loop.time() >= deadline or (remaining and remaining() <= 0):
                    raise
                return (await vectors(encoder,[query]))[0]
    except TimeoutError:
        raise DependencyUnavailable from None


async def search(store: Knowledge, query: Search) -> dict:
    start = perf_counter()
    if query.rerank and store.reranker is None:
        raise Problem(400, "INVALID_REQUEST", "尚未启用精排，请关闭 rerank")
    warnings, applied = [], False
    vector = None
    if query.strategy != "BM25":
        try:
            vector = await query_vector(store.encoder(), query.query)
        except TemporaryUnavailable:
            if not query.allow_fallback:
                raise
            query = query.model_copy(update={"strategy":"BM25"})
            warnings.append("VECTOR_TEMPORARILY_UNAVAILABLE")
    nearby, task = [], None
    # 两路在同一快照读取。离开事务后只对已取出的正文打分，不按 ID 回查。
    async with store.sessions() as session:
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        if vector is not None:
            await store.check_model(session)
            nearby = await nearest(session, vector)
        if query.strategy != "VECTOR":
            task = await index_for(store, session)
    # 单个等待者取消不影响共享构建；等待前已释放数据库连接。
    snapshot = await asyncio.shield(task) if task else None
    hits = await asyncio.to_thread(combine, query, nearby, snapshot)
    if query.rerank and hits:
        scores = await rescore(store.reranker, query.query, [h["excerpt"] for h in hits])
        if scores is None:
            warnings.append("RERANK_UNAVAILABLE")
        else:
            applied = True
            hits = [dict(hits[s.index], id=f"D{n}", rerankScore=s.score) for n,s in enumerate(scores,1)]
    return dict(strategy=query.strategy, rerankApplied=applied, warnings=warnings, hits=hits[:query.top_k],
                elapsedMs=round((perf_counter()-start)*1000))
