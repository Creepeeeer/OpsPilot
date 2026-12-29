import asyncio
from datetime import timedelta

import pytest
from pydantic import ValidationError

from app.tools.observations import (
    LogData, LogQuery, Observation, QueueData, QueueQuery, ServiceData, ServiceQuery,
)
from app.tools.replay import REPLAY_NOW, ReplaySource


@pytest.mark.parametrize("model, fields", [
    (QueueQuery, {"queue": "other"}),
    (ServiceQuery, {"service": "database"}),
    (LogQuery, {"service": "worker", "windowMinutes": 0}),
    (LogQuery, {"service": "worker", "windowMinutes": 16}),
    (LogQuery, {"service": "worker", "windowMinutes": True}),
    (LogQuery, {"service": "worker", "windowMinutes": "5"}),
    (QueueData, {"ready": -1}),
    (QueueData, {"consumers": False}),
    (LogData, {"event": "accepted", "count": -1}),
    (LogData, {"event": "raw", "count": 1}),
    (Observation, {"query": QueueQuery(), "status": "TIMEOUT", "data": QueueData(ready=0)}),
    (Observation, {"query": QueueQuery(), "status": "OK", "observed_at": REPLAY_NOW,
                   "data": ServiceData(state="UP")}),
])
def test_invalid_input_or_result(model, fields) -> None:
    with pytest.raises(ValidationError):
        model(**fields)


@pytest.mark.parametrize("case", ["R09", "../R01", "R01.md", ""])
def test_unknown_case(case: str) -> None:
    with pytest.raises(ValueError):
        ReplaySource(case)


@pytest.mark.anyio
async def test_concurrent_queue_reads_and_missing_data() -> None:
    a, b, c = map(ReplaySource, ("R01", "R02", "R03"))
    q = QueueQuery()
    one, two, three = await asyncio.gather(a.read(q), b.read(q), c.read(q))
    assert one.status == two.status == "OK"
    assert one.data == QueueData(ready=36, unacked=0, consumers=0)
    assert two.data == QueueData(ready=0, unacked=0, consumers=1)
    assert three.status == "TIMEOUT" and three.data is None
    assert await a.read(q) == one
    assert (await a.read(ServiceQuery(service="worker"))).data.state == "STOPPED"
    backend = await b.read(ServiceQuery(service="backend"))
    assert backend.data.dispatcher_enabled is False and backend.data.state is None
    logs = LogQuery(service="backend", windowMinutes=5)
    assert (await b.read(logs)).data == LogData(event="accepted", count=12)
    assert (await b.read(LogQuery(service="backend", windowMinutes=1))).status == "UNAVAILABLE"
    assert (await c.read(logs)).status == "UNAVAILABLE"
    assert (await c.read(ServiceQuery(service="worker"))).status == "UNAVAILABLE"
    assert QueueData(ready=0).consumers is None


@pytest.mark.anyio
async def test_snapshot_and_log_freshness() -> None:
    for seconds, status in [(60, "OK"), (61, "STALE"), (-1, "STALE")]:
        source = ReplaySource("R01", lambda: REPLAY_NOW + timedelta(seconds=seconds))
        assert (await source.read(QueueQuery())).status == status
    for query in [QueueQuery(), ServiceQuery(service="worker")]:
        result = await ReplaySource("R05").read(query)
        assert result.status == "STALE"
        assert result.observed_at == REPLAY_NOW - timedelta(minutes=10)
    for minutes in (1, 15):
        result = Observation(
            query=LogQuery(service="backend", windowMinutes=minutes),
            status="OK", observed_at=REPLAY_NOW,
            data=LogData(event="accepted", count=1, last_at=REPLAY_NOW - timedelta(seconds=1)),
        )
        end = REPLAY_NOW + timedelta(minutes=minutes)
        assert result.at(end - timedelta(seconds=1)).status == "OK"
        assert result.at(end).status == "STALE"
    log = LogQuery(service="backend", windowMinutes=5)
    assert (await ReplaySource("R02", lambda: REPLAY_NOW + timedelta(seconds=301)).read(log)).status == "STALE"


@pytest.mark.anyio
async def test_service_and_log_cases() -> None:
    assert (await ReplaySource("R04").read(ServiceQuery(service="worker"))).data.state == "UP"
    six = ReplaySource("R06")
    assert (await six.read(QueueQuery())).data.consumers == 2
    assert (await six.read(ServiceQuery(service="backend"))).data.dispatcher_enabled is True
    seven = ReplaySource("R07")
    assert (await seven.read(ServiceQuery(service="sandbox"))).data.state == "STOPPED"
    query = LogQuery(service="worker", windowMinutes=5)
    assert (await seven.read(query)).data == LogData(event="sandbox_connection_failed", count=8)
    for q in [QueueQuery(), query]:
        denied = await ReplaySource("R08").read(q)
        assert denied.status == "DENIED" and denied.data is None
