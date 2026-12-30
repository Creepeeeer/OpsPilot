import pytest

from evals.retrieval import QUESTIONS, Question, corpus, expanded, inspect_miss, metrics, rank, resolve


def test_rewrite_is_additive_and_misses_are_distinct():
    assert expanded("judge_task 收回") == "judge_task 收回 回收 租约"
    assert expanded("judge_task") == "judge_task"
    assert inspect_miss(QUESTIONS["held"][1], 600) == "目标章节未进入候选"
    assert inspect_miss(QUESTIONS["dev"][8], 120) == "首块缺少锚点"
    for limit in (120, 600):
        chunks = corpus(limit)
        for q in QUESTIONS["synthetic"]:
            assert bool(resolve(chunks, q)) == bool(q.section)


def test_known_cutoffs():
    assert metrics([1, 2, 3, 4, 5, 6, None]) == pytest.approx(
        (1 / 7, 3 / 7, (1 + 1 / 2 + 1 / 3 + 1 / 4 + 1 / 5) / 7))
    assert metrics([1]) == (1, 1, 1)


def test_one_representative_per_source_and_chapter():
    chunks = [("a", "一", "前"), ("a", "一", "后"), ("b", "一", "后")]
    assert rank(chunks, [0, 1, 2], {2}) == 2
    assert rank(chunks, [0, 1, 2], {1}) is None
    assert rank(chunks, [], {2}) is None
    assert resolve(chunks, Question("问", "一", "后", "a")) == {1}
    with pytest.raises(ValueError, match="锚点丢失"):
        resolve(chunks, Question("问", "一", "缺", "a"))
