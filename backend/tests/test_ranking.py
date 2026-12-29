from pathlib import Path

import pytest

from app.knowledge.chunking import chunk_document, normalize_document
from app.retrieval.ranking import bm25, build_bm25, rrf, tokenize


def test_tokenize_mixed_text() -> None:
    assert tokenize("Judge_Task消费者，零！SSE 503 v2") == [
        "judge_task", "judge", "task", "消费", "费者", "零", "sse", "503", "v2"
    ]
    assert tokenize("next_dispatch_time") == ["next_dispatch_time", "next", "dispatch", "time"]
    assert tokenize("。!?，___") == []
    assert tokenize("") == []


def test_bm25_hand_calculation_and_query_deduplication() -> None:
    index = build_bm25({10: "READY ready worker", 2: "worker"})
    # N=2, df=1, tf=2, len=3, avgLen=2，得 ln(2) × 4.4 / 3.65。
    expected = [(10, pytest.approx(0.8355746834147286))]
    assert bm25(index, "ready") == expected
    assert bm25(index, "READY ready READY") == expected
    assert bm25(index, "ready worker")[0][1] > bm25(index, "ready")[0][1]


def test_bm25_empty_inputs_and_numeric_tie() -> None:
    assert bm25(build_bm25({}), "ready") == []
    assert bm25(build_bm25({1: "", 2: "！"}), "ready") == []
    index = build_bm25({10: "judge_task", 2: "JUDGE_TASK", 3: ""})
    assert bm25(index, "") == []
    assert bm25(index, "absent") == []
    assert [i for i, _ in bm25(index, "task")] == [2, 10]


def test_rrf_hand_calculation() -> None:
    hits = rrf([1, 2, 3], [2, 4, 1])
    assert [i for i, _ in hits] == [2, 1, 4, 3]
    assert [score for _, score in hits] == pytest.approx([
        1 / 62 + 1 / 61, 1 / 61 + 1 / 63, 1 / 62, 1 / 63
    ])


def test_rrf_empty_duplicate_and_numeric_tie() -> None:
    assert rrf([], []) == []
    assert rrf([], [10]) == [(10, 1 / 61)]
    assert rrf([10, 10, 2], []) == [(10, 1 / 61), (2, 1 / 63)]
    assert rrf([10, 2], [2, 10]) == [(2, 1 / 61 + 1 / 62), (10, 1 / 61 + 1 / 62)]


def test_runbook_bm25() -> None:
    path = Path(__file__).resolve().parents[2] / "examples" / "queue-runbook.md"
    chunks = chunk_document(normalize_document(path.read_bytes()), "手册")
    index = build_bm25({c.ordinal: c.body for c in chunks})
    for query, expected in [
        ("PENDING", "投递环节"),
        ("消费者为零", "消费环节"),
        ("沙箱连接错误", "执行与恢复"),
    ]:
        hits = bm25(index, query)
        assert chunks[hits[0][0]].section_path == f"排队排障 / {expected}"
        assert all(score > 0 for _, score in hits)
