from math import log

import pytest
from fastapi.testclient import TestClient

from app.main import app, get_model
from app.retrieval.ranking import bm25, build_bm25
from evals.demo import create_demo
from evals.offline import load_runbook

URL = "/api/demo/retrieval"


def test_single_formula():
    index = build_bm25({1: "a a", 2: "b b"})
    details = {}
    assert bm25(index, "a a", details=details) == bm25(index, "a")
    part, = details[1]
    assert part == pytest.approx({"tf": 2, "df": 1, "idf": log(2), "norm": 1.2,
                                 "score": log(2)*2*2.2/3.2, "term": "a"})


def test_manual_scope():
    demo = create_demo()
    demo.dependency_overrides[get_model] = lambda: pytest.fail("不得调用诊断")
    with TestClient(app) as normal, TestClient(demo) as client:
        assert normal.post(URL, json={"query": "test"}).status_code == 404
        for bad in [{"query": "  "}, {"topK": 0}, {"topK": 11}, {"path": "../x"}, {"index": "x"}]:
            assert client.post(URL, json={"query": "test"} | bad).status_code == 400
        for query in ["judge_task judge_task", "消费者为零", "卡了半天谁来收回任务", "zznone999"]:
            response = client.post(URL, json={"query": query, "topK": 3})
            assert response.headers["cache-control"] == "no-store"
            data = response.json()["data"]
            hits = data["results"]
            assert len(set(data["terms"])) == len(data["terms"])
            assert [(int(d["chunkId"])-1, d["score"]) for d in hits] == bm25(load_runbook()[1], query)[:3]
            print(query, [d["sectionPath"] for d in hits])
            for d in hits:
                assert d["sourceKey"] == "creepoj-queue"
                assert sum(t["score"] for t in d["parts"]) == pytest.approx(d["score"])
            assert bool(hits) == (query != "zznone999")
