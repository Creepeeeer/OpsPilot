"""冻结语料上的分层回归。CLI 不读取配置，向量适配器只能由调用方显式注入。"""
import math
from dataclasses import dataclass
from statistics import mean

from app.knowledge.search import rescore
from app.knowledge.store import Embedder, vectors
from app.retrieval.ranking import build_bm25, rrf
from evals.retrieval import QUESTIONS, corpus, metrics, rank, resolve, search

STRATEGIES = ("bm25", "rewrite", "vector", "hybrid")


@dataclass(frozen=True)
class View:
    selected: list[int]
    chars: int
    evidence: int | None
    chapter: bool
    reason: str


def select(chunks, ordered, adjacent: bool, k=5, budget=400):
    # 先固定各章代表，再按原文位置补同章下一块，章末才往前找。这里看不到题目标注。
    seen, candidates = set(), []
    for i in ordered:
        chapter = chunks[i][:2]
        if chapter in seen:
            continue
        seen.add(chapter)
        pair = [i]
        if adjacent:
            for j in (i + 1, i - 1):
                if 0 <= j < len(chunks) and chunks[j][:2] == chapter:
                    pair.append(j)
                    break
        candidates.extend(sorted(pair))

    visible, size = [], 0
    for i in candidates[:k]:
        length = len(chunks[i][2])
        if size + length <= budget:
            visible.append(i)
            size += length
    return candidates, candidates[:k], visible, size


def position(ids, targets):
    return next((n for n, i in enumerate(ids, 1) if i in targets), None)


def inspect(chunks, ordered, question, adjacent, **limits):
    candidates, cut, visible, size = select(chunks, ordered, adjacent, **limits)
    targets = resolve(chunks, question)
    evidence = position(visible, targets)
    chapter = any(chunks[i][:2] == (question.source, question.section) for i in visible)
    if not targets:
        reason = "无答案"
    elif evidence:
        reason = "命中"
    elif not targets.isdisjoint(cut):
        reason = "预算裁剪"
    elif not targets.isdisjoint(candidates):
        reason = "被截断"
    elif not targets.isdisjoint(ordered):
        reason = "去重丢失"
    else:
        reason = "未召回"
    return View(visible, size, evidence, chapter, reason)


def vector_order(rows, query, keywords=None):
    # 小语料精确余弦排序，按清单序号打破平局。与正式检索一致，每路取前 20 再融合。
    def similarity(i):
        row = rows[i]
        return math.sumprod(row, query) / (math.hypot(*row) * math.hypot(*query))

    nearby = sorted(range(len(rows)), key=lambda i: -similarity(i))[:20]
    if keywords is None:
        return nearby
    return [i for i, _ in rrf(nearby, keywords[:20])]


def report(chunks, split, strategy, orders):
    groups = {"首块": [], "相邻": []}
    for q, ordered in zip(QUESTIONS[split], orders, strict=True):
        targets = resolve(chunks, q)
        first = inspect(chunks, ordered, q, False)
        chapter = {i for i, chunk in enumerate(chunks) if chunk[:2] == (q.source, q.section)}
        print(q.text, "原始", position(ordered, targets), "章节", rank(chunks, ordered, chapter),
              "去重", rank(chunks, ordered, targets),
              "候选", ordered)
        for label, group in groups.items():
            view = first if label == "首块" else inspect(chunks, ordered, q, True)
            group.append(view)
            # D 编号只属于当前视图，清单序号在同一切分内稳定，可据此还原原文。
            ids = [f"D{n}={chunks[i][0]}@v1#{i}" for n, i in enumerate(view.selected, 1)]
            print(label, ids, view.reason, "证据位次", view.evidence,
                  "字数", view.chars, "增量", view.chars - first.chars)
    for label, group in groups.items():
        scored = [v for q, v in zip(QUESTIONS[split], group, strict=True) if q.section]
        negatives = [v for q, v in zip(QUESTIONS[split], group, strict=True) if not q.section]
        ranks = [v.evidence for v in scored]
        print("汇总", split, strategy, label, len(scored), "题 Top1 Recall@3 MRR@5",
              *(f"{m:.3f}" for m in metrics(ranks)), "章节", sum(v.chapter for v in scored),
              "正文", sum(bool(r) for r in ranks), "平均字符", round(mean(v.chars for v in scored), 1),
              "无答案非空", sum(bool(v.selected) for v in negatives), "/", len(negatives))


async def compare(splits, limit: int, strategy="all", embed: Embedder | None = None, reranker=None):
    chunks = corpus(limit)
    texts = [f"{section} {body}" for _, section, body in chunks]
    index = build_bm25(dict(enumerate(texts)))
    print("预算模拟，最多 5 块、400 正文字符，分块上限", limit, "块数", len(chunks))
    rows = []
    for name in STRATEGIES if strategy == "all" else [strategy]:
        vector = name in ("vector", "hybrid")
        if vector:
            if embed is None:
                print("跳过", name, "未授权真实模型")
                continue
            print("注入向量，仅作路由与排序验证", embed.model)
            if not rows:
                for start in range(0, len(texts), 16):
                    rows.extend(await vectors(embed, texts[start:start + 16]))
        for split in splits:
            orders = []
            for question in QUESTIONS[split]:
                text = question.text
                ids = [i for i, _ in search(index, text, name == "rewrite")] if name != "vector" else None
                if vector:
                    query, = await vectors(embed, [text])
                    ids = vector_order(rows, query, ids)
                orders.append(ids)
            report(chunks, split, name, orders)
            if reranker is not None:
                ranked = []
                for question, ids in zip(QUESTIONS[split], orders, strict=True):
                    scores = await rescore(reranker, question.text, [chunks[i][2] for i in ids[:20]])
                    if scores is None:
                        raise ValueError("精排对照不可用")
                    ranked.append([ids[s.index] for s in scores])
                report(chunks, split, name + "-模拟精排", ranked)
