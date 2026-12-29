import re
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    section_path: str
    body: str


def normalize_document(raw: bytes) -> str:
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if "\0" in text or not text.strip():
        raise ValueError("文档为空或含 NUL 字符")
    return text


def content_hash(content: str) -> str:
    """只对规范化原文判重，标题和处理参数另行比较。"""
    return sha256(content.encode("utf-8")).hexdigest()


def _blocks(content: str, markdown: bool) -> Iterator[tuple[str, str]]:
    """按原顺序产出标题路径、段落和代码块，保留块之间的换行。"""
    headings: list[tuple[int, str]] = []
    paragraph: list[str] = []
    lines = iter(content.splitlines(keepends=True))
    for line in lines:
        heading = markdown and re.match(r"^ {0,3}(#{1,6})[ \t]+(.+)", line)
        fence = markdown and re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if not heading and not fence and line.strip():
            paragraph.append(line)
            continue
        if paragraph:
            yield "text", "".join(paragraph)
            paragraph.clear()

        if heading:
            level = len(heading[1])
            while headings and headings[-1][0] >= level:
                headings.pop()
            name = re.sub(r"[ \t]+#+[ \t]*$", "", heading[2]).strip()
            if name:
                headings.append((level, name))
            yield "heading", " / ".join(name for _, name in headings)
        elif fence:
            # 闭合符必须同类且不短于开头。在此之前，井号和空行都是代码。
            marker = fence[1]
            close = re.compile(r" {0,3}" + marker + marker[0] + r"*[ \t]*\n?")
            code = [line]
            for inner in lines:
                code.append(inner)
                if close.fullmatch(inner):
                    break
            yield "code", "".join(code)
        else:
            yield "text", line
    if paragraph:
        yield "text", "".join(paragraph)


def _units(kind: str, block: str, limit: int) -> Iterator[str]:
    if len(block.removesuffix("\n")) <= limit:
        yield block
    elif kind == "code":
        yield from block.splitlines(keepends=True)
    else:
        yield from re.split(r"(?<=[。！？!?；;])|(?<=\.)(?=\s)", block)


def chunk_document(
    content: str,
    title: str,
    *,
    markdown: bool = True,
    max_chars: int = 600,
    overlap: int = 80,
) -> list[Chunk]:
    """切分已规范化的原文。长度按 Python 字符串的 Unicode 码点计算。"""
    if not 0 <= overlap < max_chars:
        raise ValueError("需要满足 0 <= overlap < max_chars")
    if not title.strip():
        raise ValueError("文档标题不能为空")

    chunks: list[Chunk] = []
    path = title
    current = ""

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(Chunk(len(chunks), path, current.strip("\n")))
        current = ""

    for kind, block in _blocks(content, markdown):
        if kind == "heading":
            flush()
            path = block or title
            continue
        for unit in _units(kind, block, max_chars):
            if len(current) + len(unit.removesuffix("\n")) > max_chars:
                flush()
            if not current and not unit.strip():
                continue
            # 只有一整句或一行仍放不下时才重叠，步长至少为一个码点。
            start = 0
            end = len(unit.removesuffix("\n"))
            while end - start > max_chars:
                current = unit[start : start + max_chars]
                flush()
                start += max_chars - overlap
            current += unit[start:]
    flush()
    if not chunks:
        raise ValueError("没有可引用的正文")
    return chunks
