"""显式注入 HTTPX 客户端。协议只执行单次请求，不调度工具。"""

import json
from dataclasses import dataclass, replace

import httpx
from langchain_core.messages import AIMessage, convert_to_openai_messages

from app.meter import current
from app.diagnosis.chat import DependencyUnavailable, ProtocolError, TemporaryUnavailable
from app.knowledge.store import validate_vectors


def client(base: str, key: str):
    url = httpx.URL(base)
    if (not url.host or url.userinfo or url.query or url.fragment or
            not (url.scheme == "https" or url.scheme == "http" and url.host in ("127.0.0.1", "::1"))):
        raise ValueError("需要受控的 HTTPS 或回环 API 地址")
    return httpx.AsyncClient(base_url=url, trust_env=False, follow_redirects=False,
                             headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=20)


async def post(http, path, **payload):
    try:
        response = await http.post(path, json=payload)
        if response.status_code in (429,502,503,504):
            raise TemporaryUnavailable
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException:
        raise TimeoutError from None
    except httpx.HTTPError:
        raise DependencyUnavailable from None
    except ValueError:
        raise ProtocolError from None


@dataclass(frozen=True)
class Chat:
    http: httpx.AsyncClient
    model: str
    tools: tuple = ()

    def bind_tools(self, tools):
        return replace(self, tools=tuple(tools))

    async def ainvoke(self, messages):
        options = {"tools": self.tools} if self.tools else {}
        data = await post(self.http, "chat/completions", model=self.model,
                          messages=convert_to_openai_messages(messages), **options)
        try:
            choice, = data["choices"]
            message = choice["message"]
            if message["role"] != "assistant" or choice.get("finish_reason") in ("length", "content_filter"):
                raise ProtocolError
            calls = []
            for item in message.get("tool_calls", []):
                if item["type"] != "function":
                    raise ProtocolError
                func = item["function"]
                calls.append({"name": func["name"], "args": json.loads(func["arguments"]), "id": item["id"]})
            content = message.get("content")
            if not calls and not isinstance(content, str):
                raise ProtocolError
            return AIMessage(content=content or "", tool_calls=calls,
                             response_metadata={"token_usage": data.get("usage")})
        except (KeyError, ValueError, TypeError, AttributeError):
            raise ProtocolError from None


@dataclass(frozen=True)
class Embeddings:
    http: httpx.AsyncClient
    model: str
    dimension: int
    retry_reads: bool = False

    async def __call__(self, texts):
        data = await post(self.http, "embeddings", model=self.model, input=texts)
        if (meter := current.get()) and isinstance(data,dict) and isinstance(data.get("usage"),dict):
            meter.tokens["embedding"].append(data["usage"].get("prompt_tokens"))
        rows = [None] * len(texts)
        try:
            # 使用响应中的 index 还原批次，不能假设服务端按输入顺序返回。
            for item in data["data"]:
                i = item["index"]
                if type(i) is not int or not 0 <= i < len(rows) or rows[i] is not None:
                    raise ProtocolError
                rows[i] = item["embedding"]
            if None in rows:
                raise ProtocolError
            return validate_vectors(rows, len(texts), self.dimension)
        except (KeyError, TypeError, DependencyUnavailable):
            raise ProtocolError from None
