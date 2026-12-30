import pytest

from app.retrieval.ranking import build_bm25
from evals.layers import compare, inspect, vector_order
from evals.retrieval import QUESTIONS, Question, corpus, metrics, rank, resolve, search
from tests.vectors import Vectors


def test_budget_and_boundaries():
    chunks = [("a", "s", "A"), ("a", "s", "BC"), ("b", "s", "D")]
    q = Question("query", "s", "BC", "a")
    assert inspect(chunks, [2], q, True).reason == "未召回"
    assert inspect(chunks, [0, 1], q, False).reason == "去重丢失"
    assert inspect(chunks, [2, 1], q, False, k=1).reason == "被截断"
    assert inspect(chunks, [0, 1], q, True, budget=2).reason == "预算裁剪"
    view = inspect(chunks, [1], q, True, budget=3)
    assert view.selected == [0, 1] and view.chars == 3 and view.evidence == 2
    assert metrics([view.evidence, None]) == (0, .5, .25)


def orders(limit, q, rewrite=False):
    chunks = corpus(limit)
    index = build_bm25({i: f"{s} {b}" for i, (_, s, b) in enumerate(chunks)})
    return chunks, [i for i, _ in search(index, q.text, rewrite)]


def test_rewrite_does_not_fix_cutoff():
    q = QUESTIONS["held"][1]
    chunks, raw = orders(600, q)
    assert inspect(chunks, raw, q, False).reason == "未召回"
    _, expanded = orders(600, q, True)
    assert rank(chunks, expanded, resolve(chunks, q)) == 7
    for adjacent in (True, False):
        assert inspect(chunks, expanded, q, adjacent).reason == "被截断"


def test_neighbour_restores_body_at_a_cost():
    q = QUESTIONS["dev"][8]
    chunks, raw = orders(120, q)
    single = inspect(chunks, raw, q, False)
    pair = inspect(chunks, raw, q, True)
    assert single.chapter and single.reason == "去重丢失"
    assert pair.evidence == 2 and pair.chars - single.chars == 52
    assert len(set(pair.selected)) == len(pair.selected) == 5


@pytest.mark.anyio
async def test_vector_routes_are_opt_in(capsys):
    rows = [[0, 1], [1, 0], [2, 0]]
    assert vector_order(rows, [1, 0]) == [1, 2, 0]
    assert vector_order(rows, [1, 0], [2]) == [2, 1, 0]
    await compare(["dev"], 120)
    output = capsys.readouterr().out
    assert "跳过 vector" in output and "跳过 hybrid" in output
    assert "汇总 dev bm25 首块 10 题 Top1 Recall@3 MRR@5 0.800 0.900 0.850" in output
    assert "章节 10 正文 9" in output and "无答案非空 2 / 2" in output
    embed = Vectors()
    await compare(["dev"], 120, embed=embed)
    output = capsys.readouterr().out
    assert embed.batches == [16, 3] + [1] * 24
    assert "汇总 dev vector 首块" in output and "汇总 dev hybrid 相邻" in output
    assert "仅作路由与排序验证" in output
