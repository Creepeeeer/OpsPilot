from pathlib import Path

import pytest

from app.knowledge.chunking import Chunk, chunk_document, content_hash, normalize_document


def test_normalization_and_hash() -> None:
    raw = b"\xef\xbb\xbfAb C  \r\n\r\n    code\r"
    text = normalize_document(raw)
    assert text == "Ab C  \n\n    code\n"
    assert content_hash(text) == content_hash(normalize_document(text.encode()))
    assert content_hash(text) != content_hash(text.lower())
    assert content_hash("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


@pytest.mark.parametrize("raw", [b"", b"\xef\xbb\xbf \r\n\t", b"a\0b", b"\xff"])
def test_invalid_document(raw: bytes) -> None:
    with pytest.raises(ValueError):
        normalize_document(raw)


def test_heading_stack_and_paragraphs() -> None:
    text = "前言\n# 根\n## 一\n短段\n\n\n保留空行\n#### 小节\n正文\n## 二\n末段\n# 新章\n尾"
    assert chunk_document(text, "标题") == [
        Chunk(0, "标题", "前言"),
        Chunk(1, "根 / 一", "短段\n\n\n保留空行"),
        Chunk(2, "根 / 一 / 小节", "正文"),
        Chunk(3, "根 / 二", "末段"),
        Chunk(4, "新章", "尾"),
    ]
    assert chunk_document(text, "纯文本", markdown=False) == [Chunk(0, "纯文本", text)]


def test_natural_boundaries_have_no_overlap() -> None:
    text = "甲乙\n\n一二。三四！五六？尾"
    parts = chunk_document(text, "手册", max_chars=6, overlap=2)
    assert [c.body for c in parts] == ["甲乙", "一二。三四！", "五六？尾"]
    assert [c.body for c in chunk_document("ab\n\ncde", "段", max_chars=5, overlap=1)] == [
        "ab", "cde"
    ]


@pytest.mark.parametrize("marker", ["````", "~~~"])
def test_fences_are_atomic_and_hide_headings(marker: str) -> None:
    code = f"{marker}py\n# 伪标题\n\n    F()\n```\n{marker}"
    text = f"# 章节\n前言\n{code}\n## 末节\n尾"
    assert chunk_document(text, "标题", max_chars=len(code), overlap=2) == [
        Chunk(0, "章节", "前言"),
        Chunk(1, "章节", code),
        Chunk(2, "章节 / 末节", "尾"),
    ]


def test_long_code_by_line_then_hard_cut() -> None:
    text = "# 根\n```\n    abcd\nABCDEFGHIJKLMN\n# inside\n```\n# 新章\ntail"
    parts = chunk_document(text, "标题", max_chars=8, overlap=2)
    assert [c.body for c in parts] == [
        "```", "    abcd", "ABCDEFGH", "GHIJKLMN", "# inside", "```", "tail"
    ]
    assert [c.section_path for c in parts] == ["根"] * 6 + ["新章"]


def test_default_overlap_reconstructs_identifier_and_stops_at_heading() -> None:
    identifier = "judge_task_0123456789" * 100
    text = f"# A\n{identifier}\n# B\n末段"
    parts = chunk_document(text, "标题")
    assert parts[-1] == Chunk(len(parts) - 1, "B", "末段")
    assert [c.body for c in parts[:-1]] == [
        identifier[i : i + 600] for i in (0, 520, 1040, 1560)
    ]
    assert parts[0].body + "".join(c.body[80:] for c in parts[1:-1]) == identifier


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (3, -1), (3, 3), (3, 4)])
def test_invalid_limits(size: int, overlap: int) -> None:
    with pytest.raises(ValueError):
        chunk_document("abc", "标题", max_chars=size, overlap=overlap)


def test_smallest_chunk_and_missing_body() -> None:
    parts = chunk_document("甲🐍b", "标题", max_chars=1, overlap=0)
    assert [c.body for c in parts] == ["甲", "🐍", "b"]
    with pytest.raises(ValueError):
        chunk_document("# 只有标题\n\n", "标题")
    with pytest.raises(ValueError):
        chunk_document("正文", "  ")


def test_runbook_sections() -> None:
    path = Path(__file__).resolve().parents[2] / "examples" / "queue-runbook.md"
    text = normalize_document(path.read_bytes())
    parts = chunk_document(text, "手册")
    assert parts == chunk_document(text, "手册")
    assert [c.ordinal for c in parts] == list(range(6))
    for term, section in [("PENDING", "投递环节"), ("unacked", "消费环节"), ("SSE", "页面显示")]:
        assert [c.section_path for c in parts if term in c.body] == [f"排队排障 / {section}"]
