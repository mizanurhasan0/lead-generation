"""Lease loss is measured from the last successful renewal (review M2b).

``SimClock`` is used rather than ``FakeClock``: the heartbeat timeout races the call against a
clock sleep, and ``FakeClock`` advances time even when that sleep is cancelled at once.
"""

import asyncio
from collections.abc import Mapping
from datetime import datetime, timedelta

import pytest

from leadatlas.domain import JsonValue, Settings
from leadatlas.jobs import TaskRegistry, Worker
from leadatlas.jobs.queue import ClaimedTask
from tests.integration.pipeline.simclock import SimClock
from tests.unit.jobs.memqueue import MemoryQueue

LEASE_S = 120.0
"""``queue_visibility_timeout_s``: a lease ends this long after its last renewal."""
HALF_LEASE_S = LEASE_S / 2
"""Without a successful renewal for this long the lease counts as lost."""
WIND_DOWN_S = 15.0
"""What a cancelled handler may need to end (06 A4.2 step 6): the margin the cancel must leave."""
BEAT_S = 30.0
"""``queue_heartbeat_interval_s``."""
LOOPS = 1000
"""Simulated seconds a test gives the worker; a worker that never cancels fails, it never hangs."""


class FlakyQueue(MemoryQueue):
    """The first ``healthy`` renewals succeed; later ones fail (``"raise"``) or never answer
    (``"hang"``)."""

    def __init__(self, clock: SimClock, mode: str, *, healthy: int = 1) -> None:
        super().__init__(clock)
        self._mode = mode
        self._healthy = healthy
        self.beats: list[datetime] = []

    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool:
        self.beats.append(self._clock.now())
        if len(self.beats) <= self._healthy:
            return await super().heartbeat(task_id, worker_id, attempt=attempt)
        if self._mode == "hang":
            await asyncio.get_running_loop().create_future()
        msg = "database unreachable"
        raise OSError(msg)


type Outcome = tuple[FlakyQueue, datetime, datetime]


async def run_until_cancelled(mode: str, *, healthy: int = 1) -> Outcome:
    """Run a worker whose renewals fail after ``healthy`` successes.

    Returns its queue, the simulated time its handler was cancelled, and the time its lease was
    last renewed.
    """
    clock = SimClock()
    queue = FlakyQueue(clock, mode, healthy=healthy)
    cancelled_at: list[datetime] = []

    async def handler(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        del payload, task
        try:
            await asyncio.get_running_loop().create_future()
        except asyncio.CancelledError:
            cancelled_at.append(clock.now())
            raise

    registry = TaskRegistry()
    registry.register("run_export", handler, max_attempts=3, slot="aux")
    await queue.enqueue("run_export", {})
    worker = Worker(queue, registry, clock, Settings(), "w1")
    await worker.claim_once()
    for _ in range(LOOPS):
        if cancelled_at:
            break
        await clock.sleep(1)
    await worker.shutdown()
    await clock.aclose()
    assert cancelled_at, "the handler was never cancelled"
    last_success = queue.beats[healthy - 1]
    assert last_success - queue.beats[0] == timedelta(seconds=BEAT_S * (healthy - 1))
    return queue, cancelled_at[0], last_success


def assert_cancelled_in_time(outcome: Outcome) -> None:
    """The handler was cancelled within half a lease of the last renewal, and at least
    ``WIND_DOWN_S`` before that renewal's lease ends: another worker cannot have taken it."""
    queue, cancelled, last_success = outcome
    lease_ends = last_success + timedelta(seconds=LEASE_S)
    assert (cancelled - last_success).total_seconds() <= HALF_LEASE_S
    assert (lease_ends - cancelled).total_seconds() >= WIND_DOWN_S
    assert queue.rows[1].status == "running"  # neither completed nor released: the lease expires


async def test_failed_renewals_cancel_well_before_the_lease_ends() -> None:
    assert_cancelled_in_time(await run_until_cancelled("raise"))


async def test_hanging_renewals_time_out_and_cancel_well_before_the_lease_ends() -> None:
    assert_cancelled_in_time(await run_until_cancelled("hang"))


@pytest.mark.parametrize("mode", ["raise", "hang"])
async def test_loss_is_measured_from_the_last_successful_renewal(mode: str) -> None:
    """Failures that begin after a long healthy period still cancel within half a lease."""
    outcome = await run_until_cancelled(mode, healthy=4)
    assert_cancelled_in_time(outcome)
    _, _, last_success = outcome
    assert last_success - outcome[0].beats[0] == timedelta(seconds=BEAT_S * 3)  # 90 s healthy


MARGIN_S = LEASE_S / 4
"""The cancel must land at least a quarter lease before ``locked_until`` (review F1)."""


class SlowThenBroken(MemoryQueue):
    """Renewal 1 renews at once but answers ``slow`` seconds late; renewal 2 fails; then hang.

    With ``cancel_hangs`` a cancelled hanging renewal needs an hour to clean up (a pool reset on
    a dead connection).
    """

    def __init__(self, clock: SimClock, slow: float, *, cancel_hangs: bool = False) -> None:
        super().__init__(clock)
        self._slow = slow
        self._cancel_hangs = cancel_hangs
        self.calls = 0

    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool:
        self.calls += 1
        if self.calls == 1:
            ok = await super().heartbeat(task_id, worker_id, attempt=attempt)
            await self._clock.sleep(self._slow)
            return ok
        if self.calls == 2 and not self._cancel_hangs:
            msg = "database unreachable"
            raise OSError(msg)
        try:
            await asyncio.get_running_loop().create_future()
        except asyncio.CancelledError:
            if self._cancel_hangs:
                await self._clock.sleep(3600)
            raise
        return False  # pragma: no cover - never answers


async def margin_before_lease_end(queue: MemoryQueue, clock: SimClock) -> float:
    """Seconds between the handler's cancellation and the end of its last renewed lease."""
    cancelled_at: list[datetime] = []

    async def handler(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        del payload, task
        try:
            await asyncio.get_running_loop().create_future()
        except asyncio.CancelledError:
            cancelled_at.append(clock.now())
            raise

    registry = TaskRegistry()
    registry.register("run_export", handler, max_attempts=3, slot="aux")
    await queue.enqueue("run_export", {})
    worker = Worker(queue, registry, clock, Settings(), "w1")
    await worker.claim_once()
    for _ in range(LOOPS):
        if cancelled_at:
            break
        await clock.sleep(1)
    lease_ends = queue.rows[1].locked_until
    assert cancelled_at, "the handler was never cancelled"
    assert lease_ends is not None
    await worker.shutdown()
    await clock.aclose()
    return (lease_ends - cancelled_at[0]).total_seconds()


@pytest.mark.parametrize("slow", [0.0, 20.0, 29.0])
async def test_late_answers_never_eat_the_safety_margin(slow: float) -> None:
    clock = SimClock()
    margin = await margin_before_lease_end(SlowThenBroken(clock, slow), clock)
    assert margin >= MARGIN_S


async def test_a_renewal_whose_cancellation_hangs_is_abandoned() -> None:
    clock = SimClock()
    margin = await margin_before_lease_end(SlowThenBroken(clock, 0, cancel_hangs=True), clock)
    assert margin >= MARGIN_S


class HungOnce(MemoryQueue):
    """Renewal number ``hung`` never answers; every other renewal succeeds at once."""

    def __init__(self, clock: SimClock, hung: int) -> None:
        super().__init__(clock)
        self._hung = hung
        self.calls = 0

    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool:
        self.calls += 1
        if self.calls == self._hung:
            await asyncio.get_running_loop().create_future()
        return await super().heartbeat(task_id, worker_id, attempt=attempt)


@pytest.mark.parametrize("hung", [1, 4])
async def test_one_hung_renewal_does_not_cancel_the_handler(hung: int) -> None:
    """The hung call times out early enough for the next renewal to beat the lease deadline."""
    clock = SimClock()
    queue = HungOnce(clock, hung)
    cancelled_at: list[datetime] = []

    async def handler(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        del payload, task
        try:
            await asyncio.get_running_loop().create_future()
        except asyncio.CancelledError:
            cancelled_at.append(clock.now())
            raise

    registry = TaskRegistry()
    registry.register("run_export", handler, max_attempts=3, slot="aux")
    await queue.enqueue("run_export", {})
    worker = Worker(queue, registry, clock, Settings(), "w1")
    await worker.claim_once()
    await clock.sleep(LEASE_S * 4)
    assert not cancelled_at
    assert queue.calls > hung + 1  # renewals went on after the hung one
    locked_until = queue.rows[1].locked_until
    assert locked_until is not None and locked_until > clock.now()
    await worker.shutdown()
    await clock.aclose()
