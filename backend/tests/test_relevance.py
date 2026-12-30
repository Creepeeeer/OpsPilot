import pytest

from app.diagnosis.report import finalize
from app.tools.replay import REPLAY_NOW
from tests.test_finalize import DOC, INTERRUPTED, observe


@pytest.mark.anyio
async def test_wrong_stage_does_not_hide_tools():
    unrelated = DOC.model_copy(update={"excerpt":"投递器扫描到期任务，核对发布日志。"})
    observations = await observe("R01", "queue", "worker")
    result = finalize(INTERRUPTED, [unrelated], observations, now=REPLAY_NOW)
    assert result.status == "SUPPORTED" and result.evidence_ids == ["T1","T2"]
    assert result.citations == []
