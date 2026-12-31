from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

from app.knowledge.store import initialize
from app.main import create_app
from app.settings import Settings
from tests.local_ai import local_ai
from tests.server import serve


async def test_url(database):
    schema = "app_" + uuid4().hex
    url = URL.create("postgresql+psycopg", username=database["user"], database=database["dbname"],
                     **{k: database[k] for k in ("host", "port", "password")})
    db = create_async_engine(url)
    try:
        async with db.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
    finally:
        await db.dispose()
    return url.update_query_dict({"options": f"-c search_path={schema},public"})


@asynccontextmanager
async def stack(database, *, trace=False):
    async with local_ai() as (ai, base):
        url = await test_url(database)
        config = Settings(url, True, base, "dummy-test","test-chat","test-vector",3,trace_enabled=trace)
        app = create_app(config)
        async with app.router.lifespan_context(app):
            store = app.state.knowledge
            await initialize(store.engine, store.encoder())
            async with serve(app) as host, httpx.AsyncClient(base_url=host, trust_env=False) as client:
                yield app, ai, client, config


async def upload(client, body, title="合成手册", key="fixture", **expected):
    return await client.post("/api/documents", data={"sourceKey":key, "title":title, **expected},
                             files={"file":("sample.md",body.encode())})
