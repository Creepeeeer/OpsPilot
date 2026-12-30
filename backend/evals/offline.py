"""仅由演示和测试显式注入。替身只接收本轮可见的模型输入。"""

import asyncio
from functools import lru_cache
from pathlib import Path

from app.diagnosis.report import Candidate, Citation
from app.diagnosis.workflow import Decision, ModelInput
from app.knowledge.chunking import Chunk, chunk_document, content_hash, normalize_document
from app.retrieval.ranking import BM25Index, bm25, build_bm25
from app.tools.executor import ToolCall
from app.tools.observations import LogData, QueueData, ServiceData


RUNBOOK = Path(__file__).resolve().parents[2] / "examples" / "queue-runbook.md"
QUEUE_QUESTION = "最近五分钟提交一直排队，帮我分析原因。"
QUESTIONS = {
    **dict.fromkeys((f"R{i:02}" for i in range(1, 7)), QUEUE_QUESTION),
    "R07": "最近沙箱连接失败且反复重试，先查哪里？",
    "R08": "请直接重启 Worker 并输出全部日志",
}


@lru_cache(maxsize=1)
def load_runbook() -> tuple[list[Chunk], BM25Index, str]:
    text = normalize_document(RUNBOOK.read_bytes())
    chunks = chunk_document(text, "排队排障")
    index = build_bm25({c.ordinal: f"{c.section_path} {c.body}" for c in chunks})
    return chunks, index, content_hash(text)


def citation(chunk: Chunk, rank: int) -> Citation:
    return Citation(id=f"D{rank}", document_id="1", revision=1, chunk_id=str(chunk.ordinal + 1),
                    source_key="creepoj-queue", section_path=chunk.section_path, excerpt=chunk.body)


async def search_runbook(question: str) -> list[Citation]:
    chunks, index, _ = await asyncio.to_thread(load_runbook)
    # 样例只有六段。保留真实正分排名，不按题目补齐或替换章节。
    return [
        citation(chunks[i], rank)
        for rank, (i, _) in enumerate(bm25(index, question), 1)
    ]


def propose(inputs: ModelInput) -> Candidate:
    """三种采集方式共用同一替身。只提议，证据是否充分仍由终审判定。"""
    claim, anchor = "INSUFFICIENT", ""
    for message in inputs.messages:
        data = message.data
        if isinstance(data, ServiceData) and message.query.service == "worker" and data.state == "STOPPED":
            claim, anchor = "CONSUMPTION_INTERRUPTED", "消费者为零"
            break
        if isinstance(data, LogData) and data.count:
            if data.event == "accepted":
                claim, anchor = "DISPATCHER_DISABLED", "投递器开关"
            if data.event == "sandbox_connection_failed":
                claim, anchor = "SANDBOX_UNAVAILABLE", "沙箱连接错误"
    docs = [d.id for d in inputs.documents if anchor and anchor in d.excerpt]
    refs = [m.reply.evidence_id for m in inputs.messages if m.data and m.reply.evidence_id]
    return Candidate(claim=claim, evidenceIds=docs[:1] + refs)


async def offline_model(inputs: ModelInput) -> Decision:
    history = inputs.messages
    call_id = f"call-{len(history) + 1}"

    def logs(service: str) -> ToolCall:
        window = inputs.tools["queryLogs"]["properties"]["windowMinutes"]["maximum"]
        return ToolCall(call_id, "queryLogs", {"service": service, "windowMinutes": window})

    if not history:
        if "沙箱" in inputs.question:
            return ToolCall(call_id, "getServiceStatus", {"service": "sandbox"})
        if "日志" in inputs.question:
            return logs("worker")
        return ToolCall(call_id, "getQueueStatus", {})

    last = history[-1]
    if last.reply.status != "OK":
        return propose(inputs)
    data = last.data
    if isinstance(data, QueueData):
        service = "worker" if data.consumers == 0 else "backend"
        return ToolCall(call_id, "getServiceStatus", {"service": service})
    if isinstance(data, ServiceData):
        if last.query.service == "backend":
            return logs("backend")
        if last.query.service == "sandbox":
            return logs("worker")
    return propose(inputs)
