import pytest

from evals.retrieval import Question, metrics, rank, resolve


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
