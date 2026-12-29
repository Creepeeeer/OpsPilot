from datetime import datetime, timedelta
from typing import Annotated, ClassVar, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


type Service = Literal["backend", "worker", "sandbox"]
type Status = Literal["OK", "UNAVAILABLE", "DENIED", "STALE", "TIMEOUT"]
type Count = Annotated[int, Field(ge=0)]
STRICT = ConfigDict(extra="forbid", frozen=True, strict=True)


class QueueQuery(BaseModel):
    model_config = STRICT
    tool: ClassVar[str] = "getQueueStatus"


class ServiceQuery(BaseModel):
    model_config = STRICT
    tool: ClassVar[str] = "getServiceStatus"
    service: Service


class LogQuery(BaseModel):
    model_config = STRICT
    tool: ClassVar[str] = "queryLogs"
    service: Service
    window_minutes: int = Field(alias="windowMinutes", ge=1, le=15)


type Query = QueueQuery | ServiceQuery | LogQuery


class QueueData(BaseModel):
    model_config = STRICT
    ready: Count | None = None
    unacked: Count | None = None
    consumers: Count | None = None


class ServiceData(BaseModel):
    model_config = STRICT
    state: Literal["UP", "STOPPED"] | None = None
    dispatcher_enabled: bool | None = None


class LogData(BaseModel):
    model_config = STRICT
    event: Literal["accepted", "sandbox_connection_failed"]
    count: Count | None
    last_at: AwareDatetime | None = None


class Observation(BaseModel):
    model_config = STRICT
    query: Query
    status: Status
    observed_at: AwareDatetime | None = None
    time_basis: Literal["SOURCE", "LOCAL_READ"] = "SOURCE"
    data: QueueData | ServiceData | LogData | None = None

    @model_validator(mode="after")
    def check_payload(self) -> Self:
        if self.status not in ("OK", "STALE"):
            if self.data is not None:
                raise ValueError("查询失败不能附带观测值")
            return self
        expected = {QueueQuery: QueueData, ServiceQuery: ServiceData, LogQuery: LogData}
        if self.observed_at is None or not isinstance(self.data, expected[type(self.query)]):
            raise ValueError("观测时间缺失或结果与工具不匹配")
        return self

    def at(self, now: datetime) -> Self:
        """读取、复用和终审时都按原始观测时间校验，不刷新缓存时间。"""
        if self.status != "OK":
            return self
        limit = timedelta(seconds=60)
        times = [self.observed_at]
        if isinstance(self.query, LogQuery):
            limit = timedelta(minutes=self.query.window_minutes)
            if isinstance(self.data, LogData) and self.data.last_at is not None:
                times.append(self.data.last_at)
        if any(not timedelta(0) <= now - t <= limit for t in times):
            return self.model_copy(update={"status": "STALE"})
        return self
