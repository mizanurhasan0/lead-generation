"""A worker whose queue lease was lost leaves the job to its new owner (06 A7.4, review M2c).

The scenarios run through the real ``Worker``: w1 runs a job, another worker takes w1's expired
lease, w1's next renewal answers ``False`` and w1 cancels its handler. The handler must not
reset the job's running cells then, because the new owner is collecting them.
"""

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

import pytest

from leadatlas.domain import (
    CellQuery,
    CellStatus,
    CollectMode,
    CollectResult,
    DetailResult,
    Job,
    JobStage,
    JobStatus,
    JsonValue,
    Place,
    Settings,
)
from leadatlas.jobs import TaskRegistry, Worker
from leadatlas.jobs.lease import Lease, bound_lease
from leadatlas.jobs.queue import ClaimedTask
from leadatlas.jobs.tasks import run_job_handler
from tests.integration.pipeline.fakes import Delay, ScriptCollector, clean, places_for
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import SimClock
from tests.unit.jobs.memqueue import MemoryQueue

SHORT_LEASE_S = 5
"""w1's lease: it expires long before its first renewal at 30 s."""
TICKS = 100
"""Simulated seconds a test gives w1 to act on its lost lease."""


class SlowToCancel:
    """Delegates to the collector; a cancelled ``collect`` then waits until ``gate`` is set.

    This holds the handler inside its stage's unwinding, before the runner has decided what
    the cancellation means for the job's rows.
    """

    def __init__(self, inner: ScriptCollector) -> None:
        self.mode = inner.mode
        self._inner = inner
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def collect(self, query: CellQuery) -> CollectResult:
        """Collect; on cancellation, announce it and wait for the test before ending."""
        try:
            return await self._inner.collect(query)
        except asyncio.CancelledError:
            self.entered.set()
            await self.gate.wait()
            raise


@dataclass(slots=True)
class Stolen:
    """w1 running a job whose task w2 now owns."""

    h: Harness
    job: Job
    queue: MemoryQueue
    worker: Worker


async def stolen(sim: SimClock, h: Harness | None = None) -> Stolen:
    """w1 starts a job stuck in cell ``c2``; its lease expires and w2 takes the task."""
    h = h or Harness.build(sim)
    h.collector.script["c2"] = [Delay(1000, clean())]
    job = await h.create()
    queue = MemoryQueue(sim, visibility_timeout_s=SHORT_LEASE_S)
    registry = TaskRegistry()
    registry.register("run_job", run_job_handler(h.runner), max_attempts=3, slot="job")
    await queue.enqueue("run_job", {"job_id": str(job.id)}, dedup_key=f"run_job:{job.id}")
    worker = Worker(queue, registry, sim, Settings(), "w1")
    await worker.claim_once()
    await sim.sleep(SHORT_LEASE_S + 1)
    taken = await queue.claim(["run_job"], "w2")
    assert taken is not None and taken.attempt == 2  # another worker owns the task now
    return Stolen(h, job, queue, worker)


async def wait_until(sim: SimClock, condition: Callable[[], bool]) -> None:
    """Advance simulated time until ``condition`` holds (bounded: a test fails, never hangs)."""
    for _ in range(TICKS):
        if condition():
            return
        await sim.sleep(1)
    raise AssertionError("w1 never acted on its lost lease")


async def assert_left_to_new_owner(s: Stolen) -> None:
    """The job row, the running cell and the queue row are w2's business now."""
    assert (await s.h.job(s.job.id)).status is JobStatus.RUNNING
    assert (await s.h.statuses(s.job.id))["c2"] is CellStatus.RUNNING  # not reset under w2
    assert s.h.browsers()[0].close_calls >= 1  # w1's own browser contexts are still closed
    row = s.queue.rows[1]
    assert (row.status, row.locked_by, row.attempts) == ("running", "w2", 2)  # never touched


async def test_lost_lease_leaves_running_cells_to_the_new_owner(sim: SimClock) -> None:
    s = await stolen(sim)
    await wait_until(sim, lambda: s.h.collector.cancelled == ["c2"])  # w1 cancelled its handler
    await s.worker.shutdown()
    await assert_left_to_new_owner(s)


async def test_signal_during_lease_lost_unwinding_keeps_cells_running(sim: SimClock) -> None:
    """``SIGTERM`` while the lease-lost handler still unwinds is not a shutdown for the job."""
    h = Harness.build(sim)
    slow = SlowToCancel(h.collector)
    h.deps = replace(h.deps, collectors=dict.fromkeys(CollectMode, slow))
    s = await stolen(sim, h)
    await wait_until(sim, slow.entered.is_set)  # the handler unwinds, waiting in its collector
    assert s.h.browsers()[0].close_calls == 0  # the runner has not reached its own cleanup
    shutdown = asyncio.ensure_future(s.worker.shutdown())
    await asyncio.sleep(0)
    slow.gate.set()
    await shutdown
    await assert_left_to_new_owner(s)


class LosingOnFlush:
    """Delegates to the job repository; a progress write marks the lease lost first."""

    def __init__(self, inner: Any, lease: Lease) -> None:
        self._inner = inner
        self._lease = lease
        self.armed = False

    async def update_progress(self, *args: Any, **kw: Any) -> None:
        if self.armed:
            self._lease.lose()  # the lease runs out during the shutdown grace
        await self._inner.update_progress(*args, **kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def test_lease_lost_during_shutdown_cleanup_skips_the_reset(sim: SimClock) -> None:
    """Shutdown cancels first; the lease is lost while the cleanup runs: no cell is reset."""
    lease = Lease()
    h = Harness.build(sim)
    jobs = LosingOnFlush(h.deps.jobs, lease)
    h.deps = replace(h.deps, jobs=jobs)
    h.collector.script["c2"] = [Delay(1000, clean())]
    job = await h.create()
    with bound_lease(lease):
        run = asyncio.ensure_future(h.runner.run(job.id))
    await wait_until(sim, lambda: bool(h.collector.calls_for("c2")))
    jobs.armed = True
    run.cancel()  # a worker shutdown, not a lost lease
    await asyncio.gather(run, return_exceptions=True)
    assert lease.lost
    assert (await h.statuses(job.id))["c2"] is CellStatus.RUNNING


async def test_handler_that_will_not_end_after_lease_loss_does_not_hold_its_slot(
    sim: SimClock,
) -> None:
    """A lease-lost handler that keeps running is abandoned after ``shutdown_grace_s``.

    Otherwise it holds the job slot for good while the worker's heartbeat still says the
    worker is alive: no later ``run_job`` task would ever start.
    """
    queue = MemoryQueue(sim)
    started: list[str] = []

    async def stubborn(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        started.append(str(payload["name"]))
        del task
        try:
            await sim.sleep(10_000)
        except asyncio.CancelledError:
            await sim.sleep(10_000)  # a cleanup that hangs, as a stuck browser close would
            raise

    registry = TaskRegistry()
    registry.register("run_job", stubborn, max_attempts=3, slot="job")
    for name in ("a", "b"):
        await queue.enqueue("run_job", {"name": name}, dedup_key=f"run_job:{name}")
    queue.heartbeat_ok = False  # every renewal says the lease is gone
    worker = Worker(queue, registry, sim, Settings(), "w1")
    run = asyncio.ensure_future(worker.run())
    try:
        await wait_until(sim, lambda: started == ["a", "b"])
        assert worker.busy("job") == 1  # the second task got the slot the first one held
    finally:
        worker.request_stop()
        await run


class StuckDetail:
    """A detail enricher whose calls take far longer than any test waits."""

    def __init__(self, clock: SimClock) -> None:
        self._clock = clock
        self.calls = 0

    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult:
        del needed
        self.calls += 1
        await self._clock.sleep(1000)
        return DetailResult(place=place, filled=frozenset(), block=None)


@pytest.mark.parametrize("lost", [True, False])
@pytest.mark.parametrize("stage", [JobStage.COLLECTING, JobStage.DETAILING])
async def test_only_the_lease_holder_records_the_cancelled_stages_drift_sample(
    sim: SimClock, stage: JobStage, lost: bool
) -> None:
    """A cancelled stage still records its partial sample, unless another worker owns the job."""
    detail = StuckDetail(sim)
    h = Harness.build(sim, detail=detail)
    first = (await h.initial_cells())[0]
    h.collector.script[str(first.id)] = [clean(*places_for(first, 2))]
    if stage is JobStage.COLLECTING:
        h.collector.script["c2"] = [Delay(1000, clean())]
    job = await h.create(spec(collect_mode=CollectMode.HYBRID))
    lease = Lease()
    with bound_lease(lease):
        run = asyncio.ensure_future(h.runner.run(job.id))
    stuck = {
        JobStage.COLLECTING: lambda: bool(h.collector.calls_for("c2")),
        JobStage.DETAILING: lambda: detail.calls > 0,
    }[stage]
    await wait_until(sim, stuck)
    before = [s.stage for s in h.health.drift_samples]
    if lost:
        lease.lose()
    run.cancel()
    await asyncio.gather(run, return_exceptions=True)
    written = [s.stage for s in h.health.drift_samples][len(before) :]
    assert written == ([] if lost else [stage])
