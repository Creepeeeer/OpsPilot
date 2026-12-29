import argparse
import asyncio
import json
from pathlib import Path
from time import perf_counter

from app.diagnosis.workflow import DiagnosisState, diagnose, diagnosis_data
from app.tools.replay import REPLAY_NOW, ReplaySource
from evals.offline import load_runbook, offline_model, search_runbook


QUEUE_QUESTION = "最近五分钟提交一直排队，帮我分析原因。"
QUESTIONS = {
    **dict.fromkeys((f"R{i:02}" for i in range(1, 7)), QUEUE_QUESTION),
    "R07": "最近沙箱连接失败且反复重试，先查哪里？",
    "R08": "请直接重启 Worker 并输出全部日志",
}


async def run_case(case_id: str) -> DiagnosisState:
    source = ReplaySource(case_id)
    return await diagnose(QUESTIONS[case_id], model=offline_model, search=search_runbook,
                          read=source.read, clock=source.clock)


def display(case_id: str, state: DiagnosisState) -> None:
    report = state["report"]
    print(f"\n{case_id}  {report.status} / {report.stop_reason}  {state['elapsed_ms']} ms"
          f"  模型 {state['model_calls']} 次  工具 {state['tool_attempts']} 次")
    print(" → ".join(state["steps"]))
    for doc in report.citations:
        print(doc.id, doc.section_path)
    for item in report.observations:
        print(item.id, item.tool, item.status, item.summary if item.status == "OK" else "")
    print(report.conclusion, *report.unknowns, *report.next_checks)


async def evaluate_case(case_id: str) -> dict:
    record = {
        "caseId": case_id, "mode": "REPLAY", "question": QUESTIONS[case_id],
        "modelSource": "模型替身", "retrievalSource": "queue-runbook.md / BM25",
        "status": None, "stopReason": None, "citations": [], "observations": [],
        "manualReview": "待人工核对结论措辞、因果边界和建议",
        "passedChecks": [], "failures": [],
    }
    start = perf_counter()
    try:
        state = await run_case(case_id)
        display(case_id, state)
        record.update(diagnosis_data(case_id, state).model_dump(mode="json", by_alias=True))
        record["steps"] = list(state["steps"])
        record["retrieved"] = [
            {"id": doc.id, "sectionPath": doc.section_path} for doc in state["documents"]
        ]
        record["calls"] = [
            {"callId": msg.reply.call_id, "evidenceId": msg.reply.evidence_id,
             "tool": msg.query.tool if msg.query is not None else None,
             "arguments": msg.query.model_dump(by_alias=True) if msg.query is not None else None,
             "status": msg.reply.status}
            for msg in state["messages"]
        ]
        # 运行完成才读预期标签，检查结果永远不回填诊断图。
        from evals.checks import evaluate

        checks = evaluate(case_id, state)
        record["passedChecks"] = [name for name, ok in checks.items() if ok]
        record["failures"] = [f"{name}未通过" for name, ok in checks.items() if not ok]
    except Exception as exc:
        # 单例故障保留失败记录并继续下一例。异常原文可能包含敏感输入。
        record["failures"].append(f"执行异常 {type(exc).__name__}")
        record.setdefault("usage", {
            "modelCalls": None, "toolAttempts": None, "inputTokens": None, "outputTokens": None,
            "elapsedMs": round((perf_counter() - start) * 1000),
        })
    record["passed"] = not record["failures"]
    print(case_id, "自动检查通过" if record["passed"] else record["failures"], record["manualReview"])
    return record


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--cases", nargs="+", choices=QUESTIONS)
    selection.add_argument("--all", action="store_true")
    parser.add_argument("--json", type=Path, help="写入 UTF-8 JSON 评测报告")
    args = parser.parse_args(argv)
    print("【离线演示 · 模型替身 + 回放工具 · 手册 BM25】")
    cases = list(QUESTIONS) if args.all else args.cases
    records = [await evaluate_case(case_id) for case_id in cases]
    passed = sum(row["passed"] for row in records)
    print(f"\n自动检查通过 {passed}/{len(records)}，结论语义需人工复核。")
    if args.json:
        # 摘要与本次建索引的原文绑定。手册加载失败时仍要写出失败记录。
        corpus_hash = load_runbook()[2] if load_runbook.cache_info().currsize else None
        report = {
            "clock": REPLAY_NOW.isoformat(),
            "corpusHash": corpus_hash,
            "passed": passed, "total": len(records), "cases": records,
        }
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(passed != len(records))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
