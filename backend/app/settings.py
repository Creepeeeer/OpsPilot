import os
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine

from app.meter import Prices
from app.compatible import Chat, Embeddings, client
from app.knowledge.store import Knowledge


@dataclass(frozen=True)
class Settings:
    database: str | URL | None = field(default=None, repr=False)
    enabled: bool = False
    base: str = field(default="", repr=False)
    key: str = field(default="", repr=False)
    chat_model: str = ""
    embed_model: str = ""
    dimension: int = 0
    trace_enabled: bool = False
    prices: Prices | None = None

    @classmethod
    def from_env(cls):
        # 仅显式配置入口读取项目变量，不发现个人 SDK 配置或默认服务。
        db = os.getenv("OPSPILOT_DB_URL") or None
        trace = os.getenv("OPSPILOT_TRACE_ENABLED","").lower()=="true"
        if os.getenv("OPSPILOT_EXTERNAL_AI_ENABLED", "").lower() != "true":
            return cls(database=db, trace_enabled=trace)
        return cls(db, True, os.getenv("OPSPILOT_API_BASE",""), os.getenv("OPSPILOT_API_KEY",""),
                   os.getenv("OPSPILOT_CHAT_MODEL",""), os.getenv("OPSPILOT_EMBED_MODEL",""),
                   int(os.getenv("OPSPILOT_EMBED_DIM") or 0), trace)


def resources(config: Settings):
    @asynccontextmanager
    async def lifespan(app):
        async with AsyncExitStack() as stack:
            embed = chat = None
            if config.enabled and config.base and (config.chat_model or config.embed_model):
                http = await stack.enter_async_context(client(config.base, config.key))
                if config.chat_model:
                    chat = Chat(http, config.chat_model)
                if config.embed_model and 1 <= config.dimension <= 16000:
                    embed = Embeddings(http, config.embed_model, config.dimension)
            app.state.prices = config.prices
            app.state.chat = chat
            if config.database:
                engine = create_async_engine(config.database, hide_parameters=True)
                stack.push_async_callback(engine.dispose)
                app.state.knowledge = Knowledge(engine, embed)
            app.state.trace_sessions = app.state.knowledge.sessions if config.database and config.trace_enabled else None
            try:
                yield
            finally:
                app.state.trace_sessions = None
                app.state.chat = None
                app.state.knowledge = None
    return lifespan
