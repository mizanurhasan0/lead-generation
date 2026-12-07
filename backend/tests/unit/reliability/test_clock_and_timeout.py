"""``SystemClock``, ``SystemRng`` and the clock-based timeout helper."""

import asyncio
from datetime import UTC

import pytest

from leadatlas.reliability import SystemClock, SystemRng, new_uuid
from leadatlas.reliability.timeout import run_with_timeout
from tests.unit.reliability.support import ManualClock


async def test_system_clock_is_utc_and_zero_sleep_returns() -> None:
    clock = SystemClock()
    assert clock.now().tzinfo is UTC
    await clock.sleep(-1)


def test_system_rng_seeded_is_reproducible() -> None:
    a, b = SystemRng(seed=3), SystemRng(seed=3)
    assert a.uniform(0, 1) == b.uniform(0, 1)
    assert a.gauss(0, 1) == b.gauss(0, 1)
    items = (1, 2, 3, 4)
    shuffled = a.shuffle(items)
    assert shuffled == b.shuffle(items)
    assert sorted(shuffled) == list(items)
    assert items == (1, 2, 3, 4)


async def test_timeout_returns_result() -> None:
    clock = ManualClock()

    async def work() -> int:
        return 7

    assert await run_with_timeout(clock.sleep(60), work()) == 7


async def test_timeout_raises_and_cancels() -> None:
    clock = ManualClock()
    cancelled = asyncio.Event()

    async def hang() -> int:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        return 0  # pragma: no cover - never reached

    task = asyncio.create_task(run_with_timeout(clock.sleep(60), hang()))
    await clock.run_until_done(task)
    with pytest.raises(TimeoutError):
        task.result()
    assert cancelled.is_set()
    assert clock.elapsed() == 60


async def test_timeout_propagates_errors() -> None:
    clock = ManualClock()

    async def boom() -> int:
        raise KeyError("x")

    with pytest.raises(KeyError):
        await run_with_timeout(clock.sleep(60), boom())


async def test_outer_cancel_cancels_both() -> None:
    clock = ManualClock()
    started = asyncio.Event()

    async def hang() -> int:
        started.set()
        await asyncio.Event().wait()
        return 0  # pragma: no cover - never reached

    task = asyncio.create_task(run_with_timeout(clock.sleep(60), hang()))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_new_uuid_is_random_version_4() -> None:
    first, second = new_uuid(), new_uuid()
    assert first.version == 4
    assert first != second
