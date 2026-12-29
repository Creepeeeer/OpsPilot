"""仅供显式注入的队列详情读取器。默认应用不实例化，不发现服务。"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import httpx

from app.tools.executor import ToolExecutor
from app.tools.observations import Observation, Query, QueueData, QueueQuery


@dataclass(frozen=True)
class QueueTarget:
    origin: str
    vhost: str
    queue: str
    auth: httpx.BasicAuth = field(repr=False)

    def __post_init__(self):
        parsed = urlsplit(self.origin)
        if (not parsed.hostname or parsed.username is not None or parsed.port == 0
                or self.origin != f"{parsed.scheme}://{parsed.netloc}"
                or "\\" in self.origin or any(c.isspace() for c in self.origin)
                or not (parsed.scheme == "https" or (
                    parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1")))):
            raise ValueError("管理地址只能包含受控协议、主机与可选端口")
        if any(not part or part in (".", "..") for part in (self.vhost, self.queue)):
            raise ValueError("必须指定唯一虚拟主机和队列")

    @property
    def url(self) -> str:
        # 两个参数分别作为单一路径段编码，默认 vhost 的斜线必须保留为 %2F。
        return f"{self.origin}/api/queues/{quote(self.vhost, safe='')}/{quote(self.queue, safe='')}"


@dataclass(frozen=True)
class RabbitQueueSource:
    target: QueueTarget
    client: httpx.AsyncClient
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    async def read(self, query: Query, *, remaining: float = ToolExecutor.TOOL_SECONDS) -> Observation:
        unavailable = Observation(query=query, status="UNAVAILABLE")
        if not isinstance(query, QueueQuery):
            return unavailable
        # 外层执行器仍以整次诊断的单调截止时刻为硬上限。独立调用也限制总等待时间。
        budget = min(remaining, ToolExecutor.TOOL_SECONDS)
        if budget <= 0:
            return Observation(query=query, status="TIMEOUT")
        try:
            async with asyncio.timeout(budget):
                response = await self.client.get(self.target.url, auth=self.target.auth,
                                                 follow_redirects=False, timeout=budget)
            if response.status_code in (401, 403):
                return Observation(query=query, status="DENIED")
            if response.status_code != 200:
                return unavailable
            payload = response.json()
            if not isinstance(payload, dict):
                return unavailable
            if (payload.get("name", self.target.queue) != self.target.queue
                    or payload.get("vhost", self.target.vhost) != self.target.vhost):
                return unavailable
            data = QueueData(ready=payload["messages_ready"],
                             unacked=payload["messages_unacknowledged"], consumers=payload["consumers"])
            if None in (data.ready, data.unacked, data.consumers):
                return unavailable
        except (TimeoutError, httpx.TimeoutException):
            return Observation(query=query, status="TIMEOUT")
        except (httpx.HTTPError, ValueError, KeyError, OSError):
            return unavailable
        # 只知道本机读完的时间，管理 API 的统计采样可能更早。
        return Observation(query=query, status="OK", data=data,
                           observed_at=self.clock(), time_basis="LOCAL_READ")
