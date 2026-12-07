"""Serialisation, write-through and sweep of ``PersistentCircuitBreaker`` (06 B3.3, B3.4)."""

import asyncio

import pytest

from leadatlas.domain import (
    BreakerRecord,
    BreakerState,
    FailureCause,
    InvalidInput,
    Settings,
    StorageError,
)
from leadatlas.reliability import BreakerPolicy, PersistentCircuitBreaker
from leadatlas.reliability import breaker as breaker_module
from tests.fakes import FakeClock, InMemoryHealthRepo

POLICY = BreakerPolicy.from_settings(Settings())


class CountingRepo(InMemoryHealthRepo):
    def __init__(self, fail_saves: int = 0) -> None:
        super().__init__()
        self.saves: list[BreakerRecord] = []
        self.loads = 0
        self._fail_saves = fail_saves

    async def load_breaker(self, target: str) -> BreakerRecord | None:
        self.loads += 1
        await asyncio.sleep(0)
        return await super().load_breaker(target)

    async def save_breaker(self, record: BreakerRecord) -> None:
        await asyncio.sleep(0)
        if self._fail_saves:
            self._fail_saves -= 1
            msg = "database down"
            raise StorageError(msg)
        self.saves.append(record)
        await super().save_breaker(record)


async def test_concurrent_failures_single_open() -> None:
    repo = CountingRepo()
    breaker = PersistentCircuitBreaker(repo, FakeClock(), POLICY)
    await asyncio.gather(
        *(breaker.record_failure("google.detail", FailureCause.HTTP_429) for _ in range(3))
    )
    record = repo.breakers["google.detail"]
    assert record.state is BreakerState.OPEN
    assert record.consecutive_failures == 2
    assert record.multiplier == 1
    assert [s.state for s in repo.saves] == [BreakerState.CLOSED, BreakerState.OPEN]
    assert repo.loads == 1


async def test_healthy_path_no_db_write() -> None:
    repo = CountingRepo()
    breaker = PersistentCircuitBreaker(repo, FakeClock(), POLICY)
    for _ in range(100):
        assert (await breaker.allow("google.search")).allowed
        await breaker.record_success("google.search")
    assert repo.saves == []
    assert repo.loads == 1


async def test_success_after_failure_is_written() -> None:
    repo = CountingRepo()
    breaker = PersistentCircuitBreaker(repo, FakeClock(), POLICY)
    await breaker.record_failure("google.search", FailureCause.TIMEOUT)
    await breaker.record_success("google.search")
    assert [s.consecutive_failures for s in repo.saves] == [1, 0]


async def test_failed_save_keeps_memory_and_is_retried() -> None:
    repo = CountingRepo(fail_saves=1)
    breaker = PersistentCircuitBreaker(repo, FakeClock(), POLICY)
    await breaker.record_failure("google.search", FailureCause.CAPTCHA)
    assert repo.saves == []
    assert (await breaker.snapshot("google.search")).consecutive_failures == 1
    await breaker.allow("google.search")  # row 1 writes nothing, but the dirty record is retried
    assert [s.consecutive_failures for s in repo.saves] == [1]


async def test_restart_restores_open_state() -> None:
    repo = InMemoryHealthRepo()
    clock = FakeClock()
    first = PersistentCircuitBreaker(repo, clock, POLICY)
    await first.record_failure("google.search", FailureCause.CAPTCHA)
    await first.record_failure("google.search", FailureCause.CAPTCHA)
    clock.advance(50)
    second = PersistentCircuitBreaker(repo, clock, POLICY)
    decision = await second.allow("google.search")
    assert not decision.allowed
    assert decision.retry_after_s == 250


async def test_unknown_target_raises() -> None:
    breaker = PersistentCircuitBreaker(InMemoryHealthRepo(), FakeClock(), POLICY)
    with pytest.raises(InvalidInput):
        await breaker.allow("example.com")


async def test_expired_record_starts_fresh_without_sweep() -> None:
    repo = InMemoryHealthRepo()
    clock = FakeClock()
    breaker = PersistentCircuitBreaker(repo, clock, POLICY)
    await breaker.record_failure("google.search", FailureCause.TIMEOUT)
    clock.advance(3601)
    await breaker.record_failure("google.search", FailureCause.TIMEOUT)
    assert repo.breakers["google.search"].consecutive_failures == 1


async def test_sweep_keeps_active_and_trims_closed_sites(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(breaker_module, "MAX_SITE_RECORDS", 2)
    clock = FakeClock()
    breaker = PersistentCircuitBreaker(InMemoryHealthRepo(), clock, POLICY)
    for name in ("a", "b", "c", "d"):
        await breaker.allow(f"site:{name}.example")
        clock.advance(1)
    for _ in range(5):
        await breaker.record_failure("site:open.example", FailureCause.HTTP_5XX)
    await breaker.sweep()
    assert set(breaker.targets) == {"site:d.example", "site:open.example"}


async def test_sweep_skips_busy_target() -> None:
    breaker = PersistentCircuitBreaker(CountingRepo(), FakeClock(), POLICY)
    pending = asyncio.ensure_future(breaker.allow("google.search"))  # suspended in the load
    await asyncio.sleep(0)
    await breaker.sweep()
    assert "google.search" in breaker.targets
    assert (await pending).allowed


class HangingSaveRepo(InMemoryHealthRepo):
    def __init__(self) -> None:
        super().__init__()
        self.hang = True
        self.started = asyncio.Event()

    async def save_breaker(self, record: BreakerRecord) -> None:
        if self.hang:
            self.started.set()
            await asyncio.Event().wait()
        await super().save_breaker(record)


def stored_state(repo: InMemoryHealthRepo) -> BreakerState:
    return repo.breakers["google.search"].state


async def test_cancelled_save_is_retried_and_open_state_survives_restart() -> None:
    repo = HangingSaveRepo()
    clock = FakeClock()
    breaker = PersistentCircuitBreaker(repo, clock, POLICY)
    repo.hang = False
    await breaker.record_failure("google.search", FailureCause.CAPTCHA)
    repo.hang = True
    opening = asyncio.create_task(breaker.record_failure("google.search", FailureCause.CAPTCHA))
    await repo.started.wait()
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert stored_state(repo) is BreakerState.CLOSED
    repo.hang = False
    assert not (await breaker.allow("google.search")).allowed  # row 5 writes nothing itself
    assert stored_state(repo) is BreakerState.OPEN
    restarted = PersistentCircuitBreaker(repo, clock, POLICY)
    assert not (await restarted.allow("google.search")).allowed
