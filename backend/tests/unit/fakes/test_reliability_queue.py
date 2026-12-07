from collections.abc import Mapping

import pytest
from pydantic import SecretStr

from leadatlas.domain import BreakerDecision, BreakerState, FailureCause, JsonValue, Proxy
from leadatlas.domain.errors import QueueError
from tests.fakes import (
    ALLOW,
    FakeCircuitBreaker,
    FakeClock,
    FakeProxyPool,
    FakeRateLimiter,
    FakeTaskQueue,
)

OPEN = BreakerDecision(allowed=False, state=BreakerState.OPEN, retry_after_s=60.0)


async def test_rate_limiter_records_and_waits() -> None:
    clock = FakeClock()
    limiter = FakeRateLimiter(clock, wait_s=2.0)
    await limiter.acquire("google.search")
    await limiter.acquire("google.search")
    await limiter.acquire("nominatim")
    assert limiter.count("google.search") == 2
    assert clock.sleeps == [2.0, 2.0, 2.0]
    plain = FakeRateLimiter()
    await plain.acquire("x")
    assert plain.acquired == ["x"]


async def test_breaker_scripted_then_default() -> None:
    breaker = FakeCircuitBreaker()
    breaker.script("google.search", OPEN)
    assert await breaker.allow("google.search") == OPEN
    assert await breaker.allow("google.search") == ALLOW
    await breaker.record_failure("google.search", FailureCause.HTTP_429)
    await breaker.record_success("site:a.example")
    assert breaker.allow_calls == ["google.search", "google.search"]
    assert breaker.failures == [("google.search", FailureCause.HTTP_429)]
    assert breaker.successes == ["site:a.example"]
    assert await FakeCircuitBreaker(default=OPEN).allow("x") == OPEN


def test_proxy_pool_round_robin_and_direct() -> None:
    p1 = Proxy(url=SecretStr("http://a:1"), scheme="http", label="a")
    p2 = Proxy(url=SecretStr("http://b:1"), scheme="http", label="b")
    pool = FakeProxyPool([p1, p2])
    assert [pool.acquire("s") for _ in range(3)] == [p1, p2, p1]
    pool.report(p1, ok=False)
    assert pool.reports == [(p1, False)]
    empty = FakeProxyPool()
    assert empty.acquire("s") is None
    assert empty.acquired == [("s", None)]


async def test_task_queue_records_and_deduplicates() -> None:
    queue = FakeTaskQueue()
    await queue.enqueue("crawl", {"domain": "a.example"}, dedup_key="a")
    await queue.enqueue("crawl", {"domain": "a.example"}, dedup_key="a")
    await queue.enqueue("crawl", {"domain": "b.example"})
    assert [t.payload["domain"] for t in queue.enqueued] == ["a.example", "b.example"]
    assert len(queue.deduplicated) == 1


async def test_task_queue_runs_inline() -> None:
    seen: list[Mapping[str, JsonValue]] = []

    async def handler(payload: Mapping[str, JsonValue]) -> None:
        seen.append(payload)

    queue = FakeTaskQueue({"crawl": handler})
    await queue.enqueue("crawl", {"n": 1})
    assert seen == [{"n": 1}]
    with pytest.raises(QueueError, match="no handler"):
        await queue.enqueue("score", {})
