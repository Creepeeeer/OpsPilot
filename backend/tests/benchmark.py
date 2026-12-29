"""仅在本进程创建的临时回环服务上做有限回放，不接受目标地址。"""

import asyncio
import json
import os
import platform
from math import ceil
from time import perf_counter
from timeit import timeit

import httpx

from app.diagnosis.report import Citation
from app.diagnosis.workflow import _model_input
from app.main import get_retriever
from app.retrieval.ranking import bm25, build_bm25
from evals.demo import create_demo
from tests.server import serve
from tests.test_demo import BODY, URL

TEXTS = {i: f"提交排队 检查项{i} " + ("消费者为零" if i % 2 else "投递器开关")
         for i in range(128)}
INDEX = build_bm25(TEXTS)


async def search(question):
    return [Citation(id=f"D{n}", document_id="1", revision=1, chunk_id=str(i),
                     source_key="synthetic", section_path="排队", excerpt=TEXTS[i])
            for n, (i, _) in enumerate(bm25(INDEX, question)[:5], 1)]


def percentiles(values):
    if not values:
        return "-"
    ordered = sorted(values)
    return "/".join(f"{1000 * ordered[ceil(p * len(values)) - 1]:.2f}" for p in (.50, .95))


async def status(client):
    start = perf_counter()
    response = await client.get("/api/status")
    response.raise_for_status()
    if response.json()["data"]["status"] != "UP":
        raise ValueError("status")
    return perf_counter() - start


async def stream(client, case):
    start = perf_counter()
    first = final = None
    async with client.stream("POST", URL + "/stream", json=BODY | {"caseId": case}) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
                if first is None and event == "progress":
                    first = perf_counter() - start
                if event == "error" or final is not None:
                    raise ValueError("流异常")
                if event == "final":
                    final = data["data"]
    if first is None or not final or final["caseId"] != case or final["stopReason"] not in (
        "FINAL", "MISSING_EVIDENCE"
    ):
        raise ValueError("响应不完整")
    return first, perf_counter() - start


async def batch(client, level, count):
    results, probes = [], []
    start = perf_counter()
    for offset in range(0, count, level):
        # 每批附加一次并发探针，单独统计。失败和断开均不参与成功分位数。
        requests = [stream(client, f"R{i % 3 + 1:02}") for i in range(offset, offset + level)]
        *rows, probe = await asyncio.gather(*requests, status(client), return_exceptions=True)
        results.extend(row for row in rows if isinstance(row, tuple))
        if isinstance(probe, float):
            probes.append(probe)
    elapsed = perf_counter() - start
    print(level, f"成功={len(results)} 失败={count - len(results)}",
          "首事件", percentiles([r[0] for r in results]), "完整", percentiles([r[1] for r in results]),
          f"{len(results) / elapsed:.2f} req/s", f"status {len(probes)}/{count // level}",
          percentiles(probes))
    return len(results) == count and len(probes) == count // level


async def main():
    print(platform.platform(), platform.processor(), os.cpu_count(), "Python", platform.python_version())
    print("单进程共用事件循环，128 条合成文本，回放替身，最近秩 p50/p95 ms，预热 3")
    sample = {"question": BODY["question"], "messages": (), "tool_attempts": 0,
              "documents": await search(BODY["question"])}
    print("Top5", [c.chunk_id for c in sample["documents"]], "组装输入 100 次 ms",
          round(timeit(lambda: _model_input(sample, 5), number=100) * 1000, 2))
    demo = create_demo()
    demo.dependency_overrides[get_retriever] = lambda: search
    async with serve(demo) as url, httpx.AsyncClient(base_url=url, trust_env=False) as client:
        warm = await batch(client, 1, 3)
        passed = [await batch(client, level, 30) for level in (1, 5, 10)]
        return int(not (warm and all(passed)))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
