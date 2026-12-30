import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import log1p


def tokenize(text: str) -> list[str]:
    tokens = []
    for word in re.findall(r"[A-Za-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff]+", text):
        if word.isascii():
            word = word.lower()
            if word.strip("_"):
                tokens.append(word)
                if "_" in word:
                    tokens.extend(part for part in word.split("_") if part)
        elif len(word) == 1:
            tokens.append(word)
        else:
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
    return tokens


@dataclass(frozen=True)
class BM25Index:
    lengths: dict[int, int]
    avg_length: float
    postings: dict[str, dict[int, int]]


def build_bm25(chunks: Mapping[int, str]) -> BM25Index:
    lengths = {}
    postings: dict[str, dict[int, int]] = {}
    for chunk_id, body in chunks.items():
        tokens = tokenize(body)
        lengths[chunk_id] = len(tokens)
        # 每个词在同一片段只有一条记录，记录数就是 df，记录值是 tf。
        for term, tf in Counter(tokens).items():
            postings.setdefault(term, {})[chunk_id] = tf
    avg_length = sum(lengths.values()) / len(lengths) if lengths else 0.0
    return BM25Index(lengths, avg_length, postings)


def _rank(scores: Mapping[int, float]) -> list[tuple[int, float]]:
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def bm25(index: BM25Index, query: str, *, details: dict[int, list[dict]] | None = None) -> list[tuple[int, float]]:
    if not index.avg_length:
        return []
    k1, b = 1.2, 0.75
    n = len(index.lengths)
    scores: dict[int, float] = {}
    # 保留查询词首次出现的顺序，避免重复计分和随机的浮点累加顺序。
    for term in dict.fromkeys(tokenize(query)):
        hits = index.postings.get(term, {})
        df = len(hits)
        idf = log1p((n - df + 0.5) / (df + 0.5))
        for chunk_id, tf in hits.items():
            length_ratio = index.lengths[chunk_id] / index.avg_length
            norm = k1 * (1 - b + b * length_ratio)
            part = idf * tf * (k1 + 1) / (tf + norm)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + part
            if details is not None:
                details.setdefault(chunk_id, []).append(
                    {"term": term, "tf": tf, "df": df, "idf": idf, "norm": norm, "score": part})
    return _rank(scores)


def rrf(vector: Iterable[int], keyword: Iterable[int]) -> list[tuple[int, float]]:
    scores: dict[int, float] = {}
    for ranking in (vector, keyword):
        seen = set()
        # 按原始名次计分，重复项不加分，也不改变后续项的名次。
        for rank, chunk_id in enumerate(ranking, start=1):
            if chunk_id not in seen:
                scores[chunk_id] = scores.get(chunk_id, 0.0) + 1 / (60 + rank)
                seen.add(chunk_id)
    return _rank(scores)
