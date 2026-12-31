"""冻结语料上的单变量实验。题目标注只在召回结束后使用。"""
import asyncio
from statistics import mean
from time import perf_counter

from app.retrieval.ranking import bm25, build_bm25, rrf
from evals.layers import inspect, position
from evals.retrieval import QUESTIONS, corpus, expanded, metrics, resolve


async def rewrite(text: str, provider=None, timeout=.5):
    try:
        async with asyncio.timeout(timeout):
            other = await provider(text) if provider else expanded(text)
    except TimeoutError:
        return text, "超时"
    except (ValueError, OSError):
        return text, "异常"
    if not isinstance(other, str) or not other.strip() or len(other) > 1000:
        return text, "格式"
    other = other.strip()
    if other == text:
        return text, "重复"
    # 只允许追加检索词，原文中的否定、标识、数字及单位必须完整保留。
    if not other.startswith(text + " "):
        return text, "丢失限制"
    return other, "扩展"


async def evaluate(chunks, questions, name, adjacent=False):
    # 序号是冻结清单内 (来源, 修订, 原文位置) 的唯一整数代理，两路共用同一份映射。
    index = build_bm25({i:f"{s} {b}" for i, (_,s,b) in enumerate(chunks)})
    calls = 0
    elapsed = 0.
    views = []
    for q in questions:
        start = perf_counter()
        text, reason = (q.text, "原文") if name=="bm25" else await rewrite(q.text)
        orders = []
        for query in dict.fromkeys([q.text, text] if name=="fusion" else [text]):
            orders.append([i for i,_ in bm25(index,query)[:20]])
            calls += 1
        ids = [i for i,_ in rrf(*orders)[:20]] if len(orders)==2 else orders[0]
        elapsed += perf_counter()-start
        targets = resolve(chunks,q)
        view = inspect(chunks, ids, q, adjacent)
        views.append(view)
        print(q.text, reason, "分路", [position(o,targets) for o in orders],
              "原始", position(ids,targets), "可见", view.evidence, view.reason, view.selected)
    scored = [v for v,q in zip(views,questions,strict=True) if q.section]
    negatives = [v for v,q in zip(views,questions,strict=True) if not q.section]
    ranks = [v.evidence for v in scored]
    print("汇总",name, "相邻" if adjacent else "首块",len(scored),"Top1 Recall@3 MRR@5",
          *(f"{m:.3f}" for m in metrics(ranks)), "正文",sum(map(bool,ranks)),
          "均字",round(mean(v.chars for v in scored),1), "无答案非空",
          sum(bool(v.selected) for v in negatives),"/",len(negatives),
          "查询",calls,"耗时ms",round(elapsed*1000,3))
    return views


async def experiment(chunks, questions, neighbours=False):
    baseline = await evaluate(chunks, questions, "bm25")
    for name, adjacent in [("expanded",False),("fusion",False)] + ([("bm25",True)] if neighbours else []):
        variant = await evaluate(chunks, questions, name, adjacent)
        changes = [(q.text,b.evidence,v.evidence) for q,b,v in zip(questions,baseline,variant,strict=True)
                   if b.evidence != v.evidence]
        print("变化", changes, "进出前五", [x for x in changes if None in x])


async def main():
    for split, group in QUESTIONS.items():
        print(split)
        await experiment(corpus(600),group)


if __name__ == "__main__":
    asyncio.run(main())
