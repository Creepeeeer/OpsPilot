"""同一张图、同一预算，仅替换观测采集策略。"""

import asyncio

from app.diagnosis.workflow import Decision, Model, ModelInput, diagnose
from app.tools.executor import ToolCall
from app.tools.observations import LogQuery, QueueQuery, ServiceQuery
from app.tools.replay import ReplaySource
from evals.checks import evaluate, expectation
from evals.offline import QUESTIONS, offline_model, propose, search_runbook

PLAN = (QueueQuery(), ServiceQuery(service="worker"), ServiceQuery(service="backend"),
        LogQuery(service="backend", windowMinutes=5))


async def manual_only(inputs: ModelInput) -> Decision:
    return propose(inputs)


async def fixed(inputs: ModelInput) -> Decision:
    i = len(inputs.messages)
    if i == len(PLAN):
        return propose(inputs)
    query = PLAN[i]
    return ToolCall(f"call-{i + 1}", query.tool, query.model_dump(by_alias=True))


async def run(source: ReplaySource, question: str, model: Model):
    accesses = 0

    async def read(query):
        nonlocal accesses
        accesses += 1
        return await source.read(query)

    state = await diagnose(question, model=model, read=read, clock=source.clock, search=search_runbook)
    return state, accesses


async def main() -> int:
    print("B 固定采集", PLAN)
    models = {"A": manual_only, "B": fixed, "C": offline_model}
    rows = [(case, group, *await run(ReplaySource(case), question, model))
            for case, question in QUESTIONS.items() for group, model in models.items()]
    failed = False
    for case, group, state, accesses in rows:
        expected, _, _ = expectation(case)
        report = state["report"]
        supported = report.status == "SUPPORTED"
        wrong = supported and state["candidate"].claim != expected
        lack = ("不适用" if supported else
                "正确降级" if expected == "INSUFFICIENT" else "缺证未确认")
        valid = sum(o.status == "OK" for o in report.observations)
        visible = [(m.reply.evidence_id, str(m.query) or "queue", m.reply.summary)
                   for m in state["messages"]]
        print(case, group, f"尝试/访问/有效={state['tool_attempts']}/{accesses}/{valid}",
              f"错误肯定={int(wrong)}", lack, report.stop_reason, report.conclusion,
              [doc.section_path for doc in state["documents"]], visible)
        failed |= wrong or report.stop_reason not in ("FINAL", "MISSING_EVIDENCE")
        if group == "C":
            failed |= not all(evaluate(case, state).values())
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
