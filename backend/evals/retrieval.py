"""评测清单与标注独立。所有实验开关都只作用于本模块。"""

import argparse
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from time import perf_counter

from app.knowledge.chunking import chunk_document, normalize_document
from app.retrieval.ranking import bm25, build_bm25, rrf, tokenize
from evals.offline import RUNBOOK

MANIFEST = {"creepoj-queue": RUNBOOK, "synthetic": Path(__file__).with_name("distractors.md")}


@dataclass(frozen=True)
class Question:
    text: str
    section: str = ""
    anchor: str = ""
    source: str = "creepoj-queue"


# 每题只有一个目标章节。无答案题不指定章节，按故障家族固定分组。
DISPATCH = "排队排障 / 投递环节"
CONSUME = "排队排障 / 消费环节"
EXECUTE = "排队排障 / 执行与恢复"
DISPLAY = "排队排障 / 页面显示"
QUESTIONS = {
    "dev": (
        Question("judge_task", DISPATCH, "同一事务"),
        Question("judge_task 怎么落库", DISPATCH, "同一事务"),
        Question("PENDING 就说明发布失败了吗", DISPATCH, "发布成功后"),
        Question("投递环节 MQ 消息丢失", DISPATCH, "无法判定"),
        Question("队列空了还要看哪个开关", DISPATCH, "投递器开关"),
        Question("ready 和 unacked", CONSUME, "尚未确认"),
        Question("消费者为零说明进程挂了么", CONSUME, "进程崩溃"),
        Question("消费环节 Worker 还在但一直积压", CONSUME, "吞吐"),
        Question("有消费者但 ready 在上升，是不是 Worker 挂了", CONSUME, "吞吐"),
        Question("一条消息都没人接，怎么查消费者连接", CONSUME, "消费者开关"),
        Question("哪位开发者关闭了服务"),
        Question("给出 RabbitMQ 管理端口"),
    ),
    "held": (
        Question("PROCESSING", EXECUTE, "回收扫描"),
        Question("卡了半天谁来收回任务", EXECUTE, "租约是否到期"),
        Question("Worker 领取权靠什么令牌", EXECUTE, "固定租约"),
        Question("沙箱连接错误还是业务代码错误", EXECUTE, "基础设施故障"),
        Question("执行与恢复 沙箱失败该看哪里", EXECUTE, "沙箱服务状态"),
        Question("Redis Pub/Sub 和 SSE", DISPLAY, "提交页面"),
        Question("页面显示还在排队，后端已结束", DISPLAY, "后续校准"),
        Question("排行榜延迟几秒是评测挂了吗", DISPLAY, "独立的轮询"),
        Question("提交状态通知到了浏览器靠什么", DISPLAY, "Redis Pub/Sub"),
        Question("评测结果写入成功 页面不刷新", DISPLAY, "状态订阅"),
        Question("沙箱的 CPU 配额是多少"),
        Question("TLSv1.3 cipher suites"),
    ),
    # 规则冻结后新编的合成题，单独汇报，不与旧题合算。
    "synthetic": (
        Question("派发时发到 RabbitMQ 的是整份代码吗", DISPATCH, "任务 ID"),
        Question("接单之前能重复看见 PENDING 吗", DISPATCH, "直到 Worker 领取"),
        Question("消息堆着能马上断定容量不足吗", CONSUME, "突发流量"),
        Question("那个掉线了要先核对什么开关", CONSUME, "消费者开关"),
        Question("超期以后能承诺多久恢复", EXECUTE, "不能承诺恢复时间"),
        Question("日志没动静能断定投递器关了吗", DISPATCH, "没有投递日志"),
        Question("没有权限可以重投吗", "排队排障 / 不确定情况", "重投消息"),
        Question("如何排除排行榜推送的缓存问题", DISPLAY, "短期缓存"),
        Question("题面编辑器到期后如何操作", "合成干扰材料 / 编辑租约", "重新打开页面", "synthetic"),
        Question("归档看板 ready 表示什么", "合成干扰材料 / 归档消费", "已压缩文件数", "synthetic"),
        Question("掉线重连的最大次数"),
        Question("SSE 推送的加密算法"),
    ),
}
VARIANTS = ("default", "parts", "body", "small")


def corpus(limit: int) -> list[tuple[str, str, str]]:
    return [(key, chunk.section_path, chunk.body)
            for key, path in MANIFEST.items()
            for chunk in chunk_document(normalize_document(path.read_bytes()), key, max_chars=limit)]


def resolve(chunks, question: Question) -> set[int]:
    hits = {i for i, (key, section, body) in enumerate(chunks)
            if (key, section) == (question.source, question.section) and question.anchor in body}
    if question.section and not hits:
        raise ValueError(f"锚点丢失 {question.source} {question.section} {question.anchor}")
    return hits


def rank(chunks, ordered: list[int], targets: set[int]) -> int | None:
    # 每章只展示得分最高的一块。要求展示的正文确有证据，不能用同章其他块补分。
    seen = set()
    for i in ordered:
        chapter = chunks[i][:2]
        if chapter in seen:
            continue
        seen.add(chapter)
        if i in targets:
            return len(seen)
    return None


def metrics(ranks: list[int | None]) -> tuple[float, float, float]:
    return (mean(r == 1 for r in ranks), mean(bool(r and r <= 3) for r in ranks),
            mean(1 / r if r and r <= 5 else 0 for r in ranks))


# 术语来自手册中的任务回收、投递、消费和显示环节。只在评测中追加词。
EXPANSIONS = {"收回": "回收 租约", "超期": "到期", "派发": "投递", "堆着": "积压",
              "没动静": "状态", "推送": "订阅 SSE", "掉线": "连接", "接单": "领取"}


def expanded(text: str) -> str:
    return " ".join([text, *(v for k, v in EXPANSIONS.items() if k in text)])


def search(index, query: str, rewrite: bool):
    base = bm25(index, query)
    if not rewrite or (other := expanded(query)) == query:
        return base
    return rrf((i for i, _ in base), (i for i, _ in bm25(index, other)))


def inspect_miss(question: Question, limit: int) -> str:
    chunks = corpus(limit)
    targets = resolve(chunks, question)
    index = build_bm25({i: f"{s} {b}" for i, (_, s, b) in enumerate(chunks)})
    terms = list(dict.fromkeys(tokenize(question.text)))
    ordered = [i for i, _ in bm25(index, question.text)]
    print(question.text, terms, question.section, question.anchor)
    for i in ordered[:5]:
        print(i, chunks[i][1], [t for t in terms if i in index.postings.get(t, {})], i in targets)
    same = [i for i in ordered if chunks[i][:2] == (question.source, question.section)]
    if not same:
        return "目标章节未进入候选"
    if same[0] not in targets:
        return "首块缺少锚点"
    return "目标排名 " + str(rank(chunks, ordered, targets))


def experiment(split: str, variants=VARIANTS) -> None:
    questions = QUESTIONS[split]
    table = [[] for _ in questions]
    for variant in variants:
        chunks = corpus(120 if variant == "small" else 600)
        labels = [resolve(chunks, q) for q in questions]

        def prepare(text: str) -> str:
            # 分词器本来就保留下划线两侧的词，替换为空格仅移除完整标识。
            return text.replace("_", " ") if variant == "parts" else text

        index = build_bm25({i: prepare(body if variant == "body" else f"{section} {body}")
                            for i, (_, section, body) in enumerate(chunks)})
        ranks = []
        nonempty = 0
        started = perf_counter()
        results = [search(index, prepare(q.text), variant == "rewrite") for q in questions]
        elapsed = (perf_counter() - started) * 1000
        for row, hits, targets in zip(table, results, labels, strict=True):
            if targets:
                pos = rank(chunks, [i for i, _ in hits], targets)
                ranks.append(pos)
                row.append(str(pos or "-"))
            else:
                nonempty += bool(hits)
                row.append("有" if hits else "空")
        print(split, variant, len(chunks), "块 Top1 Recall@3 MRR@5",
              *(f"{v:.3f}" for v in metrics(ranks)), "无答案非空", nonempty, f"{elapsed:.3f} ms")
    print(*variants)
    for q, row in zip(questions, table, strict=True):
        print(*row, q.text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=QUESTIONS, default=None)
    parser.add_argument("--strategy", choices=["baseline", "default", "rewrite", "compare"], default="baseline")
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--layers", choices=["all", "bm25", "rewrite", "vector", "hybrid"])
    parser.add_argument("--limit", type=int, choices=[120, 600])
    args = parser.parse_args()
    if args.limit and not args.layers:
        parser.error("--limit 仅用于 --layers")
    if args.layers:
        if args.inspect or args.strategy != "baseline":
            parser.error("--layers 单独运行，请勿混用 --inspect 或 --strategy")
        import asyncio
        from evals.layers import compare

        asyncio.run(compare([args.split] if args.split else QUESTIONS, args.limit or 600, args.layers))
        raise SystemExit
    if args.inspect:
        print(inspect_miss(QUESTIONS["held"][1], 600))
        print(inspect_miss(QUESTIONS["dev"][8], 120))
    variants = {"baseline": VARIANTS, "compare": ("default", "rewrite")}.get(args.strategy, (args.strategy,))
    for group in ([args.split] if args.split else QUESTIONS):
        experiment(group, variants)
