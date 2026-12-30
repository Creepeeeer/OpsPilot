import asyncio
import json
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from app.knowledge.store import Knowledge, Problem, vectors
from app.retrieval.ranking import bm25, build_bm25, rrf


class Search(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=1000)
    strategy: Literal["VECTOR", "BM25", "HYBRID"] = "HYBRID"
    top_k: int = Field(default=5, ge=1, le=10, alias="topK")
    rerank: bool = False


_SELECT = """
    SELECT c.id,c.document_id,d.revision,d.source_key,d.title,c.section_path,c.body
    FROM knowledge_chunk c JOIN knowledge_document d ON d.id=c.document_id
"""


async def nearest(session, vector):
    return (await session.execute(text(_SELECT + """
        ORDER BY c.embedding <=> CAST(:v AS vector), c.id LIMIT 20
    """), {"v": json.dumps(vector)})).all()


def combine(query: Search, nearby, corpus) -> list[dict]:
    rows = {r.id: r for r in [*nearby, *corpus]}
    vrank = {r.id: n for n, r in enumerate(nearby, 1)}
    index = build_bm25({r.id: f"{r.section_path} {r.body}" for r in corpus})
    keywords = bm25(index, query.query)[:20]
    krank = {i: n for n, (i, _) in enumerate(keywords, 1)}
    scores = dict(rrf(vrank, krank)) if query.strategy == "HYBRID" else {}
    order = scores if query.strategy == "HYBRID" else vrank if query.strategy == "VECTOR" else krank
    hits = []
    for n, i in enumerate(list(order)[:query.top_k], 1):
        r = rows[i]
        hits.append(dict(id=f"D{n}", documentId=str(r.document_id), revision=r.revision, title=r.title,
                         chunkId=str(i), sourceKey=r.source_key, sectionPath=r.section_path, excerpt=r.body,
                         vectorRank=vrank.get(i), keywordRank=krank.get(i), rrfScore=scores.get(i),
                         rerankScore=None))
    return hits


async def search(store: Knowledge, query: Search) -> dict:
    start = perf_counter()
    if query.rerank:
        raise Problem(400, "INVALID_REQUEST", "尚未启用精排，请关闭 rerank")
    vector = None
    if query.strategy != "BM25":
        vector, = await vectors(store.encoder(), [query.query])
    nearby, corpus = [], []
    # 两路在同一快照读取。离开事务后只对已取出的正文打分，不按 ID 回查。
    async with store.sessions() as session:
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        if vector is not None:
            await store.check_model(session)
            nearby = await nearest(session, vector)
        if query.strategy != "VECTOR":
            corpus = (await session.execute(text(_SELECT))).all()
    hits = await asyncio.to_thread(combine, query, nearby, corpus)
    return dict(strategy=query.strategy, rerankApplied=False, warnings=[], hits=hits,
                elapsedMs=round((perf_counter()-start)*1000))
