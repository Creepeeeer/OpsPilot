import pytest


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def engine(database):
    from uuid import uuid4
    from sqlalchemy import URL, text
    from sqlalchemy.ext.asyncio import create_async_engine

    schema = "test_" + uuid4().hex
    url = URL.create("postgresql+psycopg", username=database["user"], database=database["dbname"],
                     **{k: database[k] for k in ("host", "port", "password")})
    db = create_async_engine(url, connect_args={"options": f"-c search_path={schema},public"})
    try:
        async with db.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
        yield db
    finally:
        await db.dispose()
