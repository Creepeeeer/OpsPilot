"""请求内计量。子协程共享该次请求的实例，不保存文本或输入参数。"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field


class Prices(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    currency: str = Field(pattern="^[A-Z]{3}$")
    tokens_per_unit: int = Field(gt=0)
    input: Decimal | None = Field(default=None, ge=0)
    output: Decimal | None = Field(default=None, ge=0)
    embedding: Decimal | None = Field(default=None, ge=0)
    rerank_per_call: Decimal | None = Field(default=None, ge=0)


current = ContextVar("meter", default=None)


class Meter:
    def __init__(self, prices=None, clock=perf_counter):
        self.clock, self.prices = clock, prices
        self.start, self.first = clock(), None
        self.calls = {k:dict(attempts=0, success=0, failed=0, cancelled=0, elapsedMs=0)
                      for k in ("chat","embedding","rerank","tool")}
        self.cache = {"bm25":0,"tool":0}
        self.tokens = {k:[] for k in ("input","output","embedding")}

    def event(self):
        if self.first is None:
            self.first = round((self.clock()-self.start)*1000)

    def summary(self, steps=()):
        # 仅对每次回复的增量计费，不累加图中已经累计过的 Usage。
        elapsed = round((self.clock()-self.start)*1000)
        totals, gaps = {}, []
        cost = Decimal(0)
        for key, values in self.tokens.items():
            count = self.calls["embedding" if key=="embedding" else "chat"]["attempts"]
            known = [v for v in values if type(v) is int and v >= 0]
            totals[key] = dict(known=sum(known) if known else None, reported=len(known), expected=count)
            if len(known) != count:
                gaps.append(key+"Tokens")
            if count:
                rate = getattr(self.prices, key, None)
                if rate is None:
                    gaps.append(key+"Price")
                else:
                    cost += sum(known)*rate / self.prices.tokens_per_unit
        if n := self.calls["rerank"]["attempts"]:
            if not self.prices or self.prices.rerank_per_call is None:
                gaps.append("rerankPrice")
            else:
                cost += n * self.prices.rerank_per_call
        slowest = max(steps,key=lambda s:s["elapsedMs"], default=None)
        return dict(calls=self.calls,cacheHits=self.cache,tokens=totals,
                    firstEventMs=self.first,elapsedMs=elapsed,slowest=slowest,
                    amount=str(cost) if self.prices and not gaps else None,
                    currency=self.prices.currency if self.prices else None,gaps=gaps)


@contextmanager
def measure(kind):
    meter = current.get()
    if meter is None:
        yield None
        return
    row = meter.calls[kind]
    row["attempts"] += 1
    start = meter.clock()
    outcome = {"ok": True}
    try:
        yield outcome
    except asyncio.CancelledError:
        row["cancelled"] += 1
        raise
    except Exception:
        row["failed"] += 1
        raise
    else:
        row["success" if outcome["ok"] else "failed"] += 1
    finally:
        row["elapsedMs"] += round((meter.clock()-start)*1000)


def cache_hit(kind):
    if meter := current.get():
        meter.cache[kind] += 1


def chat_usage(reply):
    usage = getattr(reply, "usage_metadata", None) or getattr(reply, "response_metadata", {}).get("token_usage")
    if not isinstance(usage, dict):
        usage = {}
    values = {key:usage.get(key+"_tokens", usage.get(alias))
              for key,alias in (("input","prompt_tokens"),("output","completion_tokens"))}
    if meter := current.get():
        for key,value in values.items():
            meter.tokens[key].append(value)
    return values
