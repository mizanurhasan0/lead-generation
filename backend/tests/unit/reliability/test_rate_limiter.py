"""Rate limiter timing with a manual clock and scripted jitter (06 B2, C2)."""

import asyncio
import itertools

import pytest

from leadatlas.domain import ConfigError, InvalidInput, Settings, TokenBucketSpec
from leadatlas.reliability import LimitTable, LocalRateLimiter, TargetLimit, limits_from_settings
from leadatlas.reliability import rate_limiter as limiter_module
from tests.fakes import FakeRng
from tests.unit.reliability.support import ManualClock


def table(site: TargetLimit, **exact: TargetLimit) -> LimitTable:
    return LimitTable(exact=exact, site=site)


async def test_min_interval_and_jitter() -> None:
    clock = ManualClock()
    jitter = [0.1, -0.2, 0.3, 0.0, -0.5]
    limiter = LocalRateLimiter.from_settings(Settings(), clock, FakeRng.scripted(uniform=jitter))
    granted: list[float] = []

    async def five() -> None:
        for _ in range(5):
            await limiter.acquire("google.search")
            granted.append(clock.elapsed())

    task = asyncio.create_task(five())
    await clock.run_until_done(task)
    gaps = [round(b - a, 6) for a, b in itertools.pairwise(granted)]
    assert granted[0] == 0
    assert gaps == [2.1, 1.8, 2.3, 2.0]


async def test_fifo_fairness() -> None:
    clock = ManualClock()
    limiter = LocalRateLimiter(clock, FakeRng(), table(TargetLimit(min_interval_s=1.0)))
    order: list[tuple[str, float]] = []

    async def worker(name: str) -> None:
        await limiter.acquire("site:a.example")
        order.append((name, clock.elapsed()))

    tasks = [asyncio.create_task(worker(n)) for n in "abcd"]
    await clock.run_until_done(*tasks)
    assert order == [("a", 0.0), ("b", 1.0), ("c", 2.0), ("d", 3.0)]


async def test_targets_independent() -> None:
    clock = ManualClock()
    limiter = LocalRateLimiter(clock, FakeRng(), table(TargetLimit(min_interval_s=10.0)))
    await limiter.acquire("site:a.example")
    waiting = asyncio.create_task(limiter.acquire("site:a.example"))
    await clock.settle()
    await limiter.acquire("site:b.example")
    assert clock.elapsed() == 0
    assert not waiting.done()
    await clock.run_until_done(waiting)
    assert clock.elapsed() == 10


async def test_cancelled_waiter_consumes_no_slot() -> None:
    clock = ManualClock()
    limiter = LocalRateLimiter(clock, FakeRng(), table(TargetLimit(min_interval_s=10.0)))
    await limiter.acquire("site:a.example")
    cancelled = asyncio.create_task(limiter.acquire("site:a.example"))
    granted: list[float] = []

    async def next_waiter() -> None:
        await limiter.acquire("site:a.example")
        granted.append(clock.elapsed())

    second = asyncio.create_task(next_waiter())
    await clock.advance(5)
    cancelled.cancel()
    await clock.run_until_done(second)
    assert cancelled.cancelled()
    assert granted == [10.0]


async def test_token_bucket() -> None:
    clock = ManualClock()
    limit = TargetLimit(min_interval_s=0.0, bucket_capacity=5, bucket_refill_per_s=1 / 12)
    limiter = LocalRateLimiter(clock, FakeRng(), table(limit, **{"google.search": limit}))
    granted: list[float] = []

    async def six() -> None:
        for _ in range(6):
            await limiter.acquire("google.search")
            granted.append(round(clock.elapsed(), 6))

    task = asyncio.create_task(six())
    await clock.run_until_done(task)
    assert granted == [0, 0, 0, 0, 0, 12.0]


@pytest.mark.parametrize("target", ["google.maps", "site:", "unknown"])
async def test_unknown_target_raises(target: str) -> None:
    limiter = LocalRateLimiter.from_settings(Settings(), ManualClock(), FakeRng())
    with pytest.raises(InvalidInput):
        await limiter.acquire(target)


async def test_idle_site_states_evicted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limiter_module, "MAX_SITE_STATES", 3)
    clock = ManualClock()
    limiter = LocalRateLimiter(clock, FakeRng(), table(TargetLimit(min_interval_s=10.0)))
    for name in "abc":
        await limiter.acquire(f"site:{name}.example")
    await limiter.acquire("site:d.example")  # every state still has a future slot: none evicted
    assert limiter.state_count == 4
    await clock.advance(11)
    await limiter.acquire("site:e.example")
    assert limiter.state_count == 1


def test_limits_from_settings_defaults() -> None:
    limits = limits_from_settings(Settings())
    search = limits.lookup("google.search")
    assert (search.min_interval_s, search.jitter_low_s, search.jitter_high_s) == (2.0, -0.5, 0.5)
    detail = limits.lookup("google.detail")
    assert (detail.min_interval_s, detail.jitter_low_s, detail.jitter_high_s) == (0.0, 0.05, 0.15)
    nominatim = limits.lookup("nominatim")
    assert nominatim.min_interval_s == 2.0
    assert nominatim.jitter_low_s >= 0
    site = limits.lookup("site:acme.example")
    assert (site.min_interval_s, site.jitter_low_s, site.jitter_high_s) == (1.0, 0.0, 0.3)
    assert site.bucket_capacity is None


def test_limits_from_settings_buckets() -> None:
    settings = Settings(rate_buckets={"site": TokenBucketSpec(capacity=5, refill_per_s=0.5)})
    site = limits_from_settings(settings).lookup("site:acme.example")
    assert (site.bucket_capacity, site.bucket_refill_per_s) == (5, 0.5)


def test_limits_from_settings_rejects_unknown_bucket_class() -> None:
    settings = Settings(rate_buckets={"google": TokenBucketSpec(capacity=1, refill_per_s=1)})
    with pytest.raises(ConfigError, match="unknown target classes"):
        limits_from_settings(settings)


async def test_negative_gap_floored_at_zero() -> None:
    clock = ManualClock()
    limit = TargetLimit(min_interval_s=0.2, jitter_low_s=-0.5, jitter_high_s=-0.5)
    limiter = LocalRateLimiter(clock, FakeRng(), table(limit))
    await limiter.acquire("site:a.example")
    await limiter.acquire("site:a.example")
    assert clock.elapsed() == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"min_interval_s": -1.0},
        {"min_interval_s": 1.0, "jitter_low_s": 1.0, "jitter_high_s": 0.0},
        {"min_interval_s": 1.0, "bucket_capacity": 3},
    ],
)
def test_target_limit_validation(kwargs: dict[str, float]) -> None:
    with pytest.raises(InvalidInput):
        TargetLimit(**kwargs)  # type: ignore[arg-type]  # deliberately partial kwargs
