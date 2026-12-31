import asyncio
import json
import math
from pathlib import Path
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.meter import measure
from app.diagnosis.chat import DependencyUnavailable
from app.knowledge.chunking import chunk_document, content_hash, normalize_document


class Embedder(Protocol):
    model: str
    dimension: int

    async def __call__(self, texts: list[str]) -> list[list[float]]: ...


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def conflict():
    return Problem(409, "REVISION_CONFLICT", "文档已变化，请刷新后重试")


def mismatch():
    return Problem(409, "MODEL_MISMATCH", "向量模型或维度与知识库不一致")


def validate_vectors(rows, count: int, dimension: int):
    if not isinstance(rows, list) or len(rows) != count:
        raise DependencyUnavailable
    for row in rows:
        if not isinstance(row, list) or len(row) != dimension:
            raise mismatch()
        if (not row or any(type(v) not in (int, float) or not -3.4e38 <= v <= 3.4e38 for v in row)
                or math.hypot(*row) < 1e-37):
            raise DependencyUnavailable
    return rows


async def vectors(embed: Embedder, texts: list[str]):
    try:
        with measure("embedding"):
            return validate_vectors(await embed(texts), len(texts), embed.dimension)
    except (OSError, TimeoutError):
        raise DependencyUnavailable from None


_DIMENSION = """
    SELECT atttypmod FROM pg_attribute WHERE attrelid='knowledge_chunk'::regclass
    AND attname='embedding' AND atttypid='vector'::regtype AND NOT attisdropped
"""


async def initialize(engine: AsyncEngine, embed: Embedder):
    dim = embed.dimension
    if type(dim) is not int or not 1 <= dim <= 16000:
        raise ValueError("无效向量维度")
    await vectors(embed, ["维度探针"])
    ddl = (Path(__file__).resolve().parents[2] / "sql/init.sql").read_text(encoding="utf-8")
    async with engine.begin() as conn:
        for statement in ddl.format(dimension=dim).split(";"):
            if statement.strip():
                await conn.execute(text(statement))
        if await conn.scalar(text(_DIMENSION)) != dim:
            raise mismatch()


def prepare(raw: bytes, title: str, markdown: bool):
    try:
        content = normalize_document(raw)
        return content, content_hash(content), chunk_document(content, title, markdown=markdown)
    except ValueError:
        raise Problem(400, "INVALID_REQUEST", "请上传非空 UTF-8 文本") from None


class Knowledge:
    def __init__(self, engine: AsyncEngine, embed: Embedder | None = None, *, reranker=None):
        self.engine = engine
        self.sessions = async_sessionmaker(engine)
        self.embed = embed
        self.reranker = reranker
        self.cache_limit = 2_000_000  # 只保留一个版本，限制可缓存的索引输入字符数。
        self.index_lock = asyncio.Lock()
        self.index_tasks: dict[tuple, asyncio.Task] = {}
        self.cached_index = None

    def encoder(self):
        if not self.embed:
            raise DependencyUnavailable
        return self.embed

    async def check_model(self, session):
        embed = self.encoder()
        prefix = f"{embed.dimension}:{embed.model}|"
        if not embed.model or "|" in embed.model or len(prefix) > 235:
            raise mismatch()
        # 模型身份和实际维度都必须匹配，在同一次数据库往返中完成校验。
        wrong, dimension = (await session.execute(text(f"""
            SELECT EXISTS(SELECT FROM knowledge_document WHERE NOT starts_with(pipeline_key, :prefix)),
                   ({_DIMENSION})
        """), {"prefix": prefix})).one()
        if wrong or dimension != embed.dimension:
            raise mismatch()
        return prefix

    async def put(self, key: str, title: str, raw: bytes, markdown: bool,
                  expected: tuple[str, int] | None = None):
        content, digest, chunks = await asyncio.to_thread(prepare, raw, title, markdown)
        async with self.sessions() as session:
            pipeline = await self.check_model(session) + ("md" if markdown else "txt") + ":600:80:v1"
            old = (await session.execute(text("""
                SELECT id, revision, title, content_hash, pipeline_key FROM knowledge_document
                WHERE source_key=:key
            """), {"key": key})).first()
        result = {"sourceKey": key, "chunkCount": len(chunks)}
        # 先核对用户看到的版本，避免旧页面覆盖新内容，或误改删除后同名重建的文档。
        if expected and (not old or (str(old.id), old.revision) != expected):
            raise conflict()
        if old and (old.title, old.content_hash, old.pipeline_key) == (title, digest, pipeline):
            return dict(result, id=str(old.id), revision=old.revision, action="UNCHANGED")

        if old and expected is None:
            raise conflict()

        # 只复用同一管线、同一旧修订的完整输入。片段移动不影响编码，新证据仍分配新 ID。
        texts = [f"{c.section_path} {c.body}" for c in chunks]
        encoded = {}
        if old and old.pipeline_key == pipeline:
            async with self.sessions() as session:
                existing = (await session.execute(text("""
                    SELECT c.section_path,c.body,c.embedding::text
                    FROM knowledge_chunk c JOIN knowledge_document d ON d.id=c.document_id
                    WHERE d.id=:id AND d.revision=:rev
                """), {"id":old.id, "rev":old.revision})).all()
            for path, body, vector in existing:
                encoded[f"{path} {body}"] = json.loads(vector)
        # 保留首次出现的次序，重复段只编码一次。等待外部请求时不占连接。
        missing = list(dict.fromkeys(t for t in texts if t not in encoded))
        for offset in range(0, len(missing), 16):
            batch = missing[offset:offset + 16]
            encoded.update(zip(batch, await vectors(self.encoder(), batch), strict=True))
        rows = validate_vectors([encoded[t] for t in texts], len(chunks), self.encoder().dimension)
        params = dict(key=key, title=title, content=content, digest=digest, pipeline=pipeline)
        try:
            async with self.sessions.begin() as session:
                # 串行化短写事务中的模型身份校验，避免空库首次并发写入混用模型。
                await session.execute(text("LOCK TABLE knowledge_document IN SHARE ROW EXCLUSIVE MODE"))
                await self.check_model(session)
                if old:
                    params.update(id=old.id, revision=old.revision)
                    row = (await session.execute(text("""
                        UPDATE knowledge_document SET title=:title, content=:content, content_hash=:digest,
                        pipeline_key=:pipeline, updated_at=clock_timestamp(), revision=revision+1
                        WHERE id=:id AND revision=:revision RETURNING id, revision
                    """), params)).first()
                    if not row:
                        raise conflict()
                    await session.execute(text("DELETE FROM knowledge_chunk WHERE document_id=:id"), params)
                else:
                    row = (await session.execute(text("""
                        INSERT INTO knowledge_document(source_key,title,content,content_hash,pipeline_key)
                        VALUES (:key,:title,:content,:digest,:pipeline) RETURNING id, revision
                    """), params)).one()
                await session.execute(text("""
                    INSERT INTO knowledge_chunk(document_id,ordinal,section_path,body,embedding)
                    VALUES (:id,:ordinal,:path,:body,CAST(:vector AS vector))
                """), [dict(id=row.id, ordinal=c.ordinal, path=c.section_path, body=c.body,
                            vector=json.dumps(v)) for c, v in zip(chunks, rows, strict=True)])
                await session.execute(text("UPDATE knowledge_generation SET version=version+1"))
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise conflict() from None
            raise
        return dict(result, id=str(row.id), revision=row.revision, action="REPLACED" if old else "CREATED")

    async def documents(self, page: int, size: int):
        async with self.sessions() as session:
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            total = await session.scalar(text("SELECT count(*) FROM knowledge_document"))
            records = (await session.execute(text("""
                SELECT d.id::text AS id, d.source_key AS "sourceKey", d.title, d.revision,
                    d.updated_at AS "updatedAt", count(c.id) AS "chunkCount"
                FROM knowledge_document d LEFT JOIN knowledge_chunk c ON d.id=c.document_id
                GROUP BY d.id ORDER BY d.updated_at DESC, d.id DESC LIMIT :size OFFSET :offset
            """), {"size": size, "offset": (page-1)*size})).mappings().all()
            return dict(total=total, page=page, pageSize=size, records=[dict(r) for r in records])

    async def delete(self, doc_id: int, revision: int):
        async with self.sessions.begin() as session:
            params = {"id": doc_id, "rev": revision}
            removed = await session.scalar(text("""
                DELETE FROM knowledge_document WHERE id=:id AND revision=:rev RETURNING id
            """), params)
            if removed is None:
                if await session.scalar(text("SELECT 1 FROM knowledge_document WHERE id=:id"), params):
                    raise conflict()
                raise Problem(404, "NOT_FOUND", "文档不存在")
            await session.execute(text("UPDATE knowledge_generation SET version=version+1"))
        return {"id": str(doc_id), "deleted": True}
