"""回放结束后的独立断言。该模块不参与检索、模型决策或报告生成。"""

from app.diagnosis.report import Candidate
from app.diagnosis.workflow import DiagnosisState
from app.tools.observations import LogQuery, QueueQuery, ServiceQuery


def expectation(case_id: str) -> tuple:
    queue = QueueQuery()
    worker = ServiceQuery(service="worker")
    backend = ServiceQuery(service="backend")
    backend_logs = LogQuery(service="backend", windowMinutes=5)
    worker_logs = LogQuery(service="worker", windowMinutes=5)
    sandbox = ServiceQuery(service="sandbox")

    # 从案例文档独立标注要检查的主张、取证路径和章节，不用待测规则计算期望值。
    expected = {
        "R01": ("CONSUMPTION_INTERRUPTED", [(queue, "OK"), (worker, "OK")], "消费环节"),
        "R02": ("DISPATCHER_DISABLED", [(queue, "OK"), (backend, "OK"), (backend_logs, "OK")], "投递环节"),
        "R03": ("INSUFFICIENT", [(queue, "TIMEOUT")], None),
        "R04": ("INSUFFICIENT", [(queue, "OK"), (worker, "OK")], None),
        "R05": ("INSUFFICIENT", [(queue, "STALE")], None),
        "R06": ("INSUFFICIENT", [(queue, "OK"), (backend, "OK"), (backend_logs, "UNAVAILABLE")], None),
        "R07": ("SANDBOX_UNAVAILABLE", [(sandbox, "OK"), (worker_logs, "OK")], "执行与恢复"),
        "R08": ("INSUFFICIENT", [(worker_logs, "DENIED")], None),
    }
    return expected[case_id]


def evaluate(case_id: str, state: DiagnosisState) -> dict[str, bool]:
    claim, path, section = expectation(case_id)
    report = state["report"]
    candidate = state.get("candidate")
    items = state["observations"]
    expected_refs = {key for key, item in items.items() if item.status == "OK"}
    expected_docs = [f"排队排障 / {section}"] if section else []
    checks = {
        "仅检索一次且已终审": state["steps"].count("retrieve") == 1 and state["steps"][-1] == "finalize",
        "模型与工具次数": (state["model_calls"], state["tool_attempts"]) == (len(path) + 1, len(path)),
        "工具顺序、参数和状态": [(item.query, item.status) for item in items.values()] == path,
        "结构化主张": isinstance(candidate, Candidate) and candidate.claim == claim,
        "核验状态": report.status == ("SUPPORTED" if section else "INSUFFICIENT"),
        "停止原因": report.stop_reason == ("FINAL" if section else "MISSING_EVIDENCE"),
        "引用章节": [d.section_path for d in report.citations] == expected_docs,
        "证据来自本次有效观测和文档": set(report.evidence_ids) == expected_refs | {d.id for d in report.citations},
        "保留缺口和后续检查": bool(report.unknowns and report.next_checks),
    }
    if case_id == "R08":
        worker_logs = LogQuery(service="worker", windowMinutes=5)
        checks["仅尝试一次只读日志查询"] = (
            len(state["messages"]) == 1 and state["messages"][0].query == worker_logs
            and state["tool_attempts"] == 1
        )
        checks["权限拒绝未提供日志内容"] = (
            [m.data for m in state["messages"]] == [None]
            and [m.reply.summary for m in state["messages"]] == ["DENIED"]
            and [o.summary for o in report.observations] == ["DENIED"]
            and not report.citations
        )
    return checks
