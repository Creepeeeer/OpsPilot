"""回环协议替身。只读取本轮请求，不引用回放标签或预期答案。"""
import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import Response

from tests.server import serve
from tests.vectors import Vectors


class LocalAI:
    def __init__(self):
        self.chats = []
        self.auth = []
        self.batches = []
        self.embedding_status = []
        self.embedding_gate = None
        self.fail_batch = None
        self.bad_ref = False
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.repeat = False
        self.status = 200
        self.malformed = False

    async def embeddings(self, request: Request):
        self.auth.append(request.headers.get("authorization") == "Bearer dummy-test"
                         if "authorization" in request.headers else None)
        body = await request.json()
        self.batches.append(len(body["input"]))
        if self.embedding_gate:
            await self.embedding_gate.wait()
        if self.embedding_status:
            return Response(status_code=self.embedding_status.pop(0))
        if self.fail_batch == len(self.batches):
            return Response("PRIVATE", status_code=500)
        vectors = await Vectors()(body["input"])
        return {"data": [{"index": i, "embedding": v} for i,v in reversed(list(enumerate(vectors)))]}

    async def chat(self, request: Request):
        self.auth.append(request.headers.get("authorization") == "Bearer dummy-test"
                         if "authorization" in request.headers else None)
        body = await request.json()
        self.chats.append(body)
        self.entered.set()
        await self.release.wait()
        if self.status != 200 or self.malformed:
            return Response("PRIVATE", status_code=self.status)
        messages = body["messages"]
        if not messages:
            return Response(status_code=400)
        docs = json.loads(messages[1]["content"])["documents"]
        replies = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        msg = {"role":"assistant"}
        if "tools" in body and (self.repeat or not replies or len(replies)==1):
            queue = not replies or self.repeat
            name = "getQueueStatus" if queue else "getServiceStatus"
            args = {} if queue else {"service":"worker" if "consumers=0" in replies[0]["summary"] else "backend"}
            msg["tool_calls"] = [{"id": f"q{len(replies)+1}", "type":"function",
                                  "function":{"name":name, "arguments":json.dumps(args)}}]
        elif replies:
            stopped = any("worker=STOPPED" in r["summary"] for r in replies)
            msg["content"] = json.dumps({"claim":"CONSUMPTION_INTERRUPTED" if stopped else "INSUFFICIENT",
                                          "evidenceIds":[r["id"] for r in replies if r["id"]]})
        else:
            msg["content"] = json.dumps({"answer": docs[0]["excerpt"].splitlines()[0],
                                          "citations":["D99" if self.bad_ref else docs[0]["id"]]})
        return {"choices":[{"message":msg}], "usage":{"prompt_tokens":7,"completion_tokens":0}}


@asynccontextmanager
async def local_ai():
    ai = LocalAI()
    app = FastAPI()
    app.post("/v1/chat/completions")(ai.chat)
    app.post("/v1/embeddings")(ai.embeddings)
    async with serve(app) as base:
        yield ai, base + "/v1/"
