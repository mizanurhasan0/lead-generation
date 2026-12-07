"""``Worker``: slots, leases, failures and graceful shutdown (06 A7.5, C2 group Q)."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime

from leadatlas.domain import CellStatus, JobStatus, JsonValue, Settings
from leadatlas.jobs import TaskRegistry, Worker
from leadatlas.jobs.maintenance import Maintenance
from leadatlas.jobs.queue import ClaimedTask
from leadatlas.jobs.tasks import job_dead_letter, run_job_handler
from tests.fakes import InMemoryHealthRepo
from tests.integration.pipeline.fakes import Delay, clean
from tests.integration.pipeline.harness import Harness
from tests.integration.pipeline.simclock import SimClock
from tests.unit.jobs.memqueue import MemoryQueue

type Handler = Callable[[Mapping[str, JsonValue], ClaimedTask], Awaitable[None]]


def sleeper(sim: SimClock, seconds: float, log: list[tuple[str, datetime, datetime]]) -> Handler:
    async def handle(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        start = sim.now()
        await sim.sleep(seconds)
        log.append((str(payload["name"]), start, sim.now()))
        del task

    return handle


async def drive(worker: Worker, until: Callable[[], bool], sim: SimClock) -> None:
    run = asyncio.ensure_future(worker.run())
    for _ in range(10_000):
        if until():
            break
        await sim.sleep(1)
    worker.request_stop()
    await run


async def test_job_concurrency_one(sim: SimClock) -> None:
    queue = MemoryQueue(sim)
    log: list[tuple[str, datetime, datetime]] = []
    registry = TaskRegistry()
    registry.register("run_job", sleeper(sim, 10, log), max_attempts=3, slot="job")
    registry.register("run_export", sleeper(sim, 3, log), max_attempts=3, slot="aux")
    await queue.enqueue("run_job", {"name": "job1"}, dedup_key="run_job:1")
    await queue.enqueue("run_job", {"name": "job2"}, dedup_key="run_job:2")
    await queue.enqueue("run_export", {"name": "export"})
    worker = Worker(queue, registry, sim, Settings(), "w1")
    await drive(worker, lambda: len(log) == 3, sim)
    spans = {name: (start, end) for name, start, end in log}
    assert spans["job1"][1] <= spans["job2"][0]  # strictly one after the other
    assert spans["export"][0] < spans["job1"][1]  # the export ran alongside
    assert all(row.status == "done" for row in queue.rows.values())


async def test_handler_failure_retries_with_backoff(sim: SimClock) -> None:
    queue = MemoryQueue(sim)
    calls: list[int] = []

    async def flaky(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        del payload
        calls.append(task.attempt)
        if task.attempt < 3:
            msg = "transient"
            raise RuntimeError(msg)

    registry = TaskRegistry()
    registry.register("run_export", flaky, max_attempts=3, slot="aux")
    await queue.enqueue("run_export", {})
    worker = Worker(queue, registry, sim, Settings(), "w1")
    await drive(worker, lambda: queue.rows[1].status == "done", sim)
    assert calls == [1, 2, 3]
    assert queue.rows[1].last_error == "RuntimeError: transient"


async def test_invalid_payload_is_dead_without_retry(sim: SimClock) -> None:
    h = Harness.build(sim)
    queue = MemoryQueue(sim)
    registry = TaskRegistry()
    registry.register("run_job", run_job_handler(h.runner), max_attempts=3, slot="job")
    await queue.enqueue("run_job", {"job_id": "not-a-uuid"})
    worker = Worker(queue, registry, sim, Settings(), "w1")
    await drive(worker, lambda: queue.rows[1].status == "dead", sim)
    assert queue.rows[1].attempts == 1


async def test_heartbeat_lost_cancels_handler(sim: SimClock) -> None:
    queue = MemoryQueue(sim)
    cancelled: list[bool] = []

    async def long(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        del payload, task
        try:
            await sim.sleep(1000)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    registry = TaskRegistry()
    registry.register("run_export", long, max_attempts=3, slot="aux")
    await queue.enqueue("run_export", {})
    queue.heartbeat_ok = False
    worker = Worker(queue, registry, sim, Settings(), "w1")
    await drive(worker, lambda: bool(cancelled), sim)
    assert cancelled == [True]
    assert queue.rows[1].status == "running"  # not completed, not released: the lease expires


async def test_lease_expiry_redelivers_and_dead_marks_job_failed(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    await h.deps.jobs.transition(
        job.id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING
    )
    queue = MemoryQueue(sim)
    registry = TaskRegistry()
    registry.register("run_job", run_job_handler(h.runner), max_attempts=3, slot="job",
                      on_dead=job_dead_letter(h.deps.jobs, h.deps.signals))  # fmt: skip
    queue.dead_letter = registry.on_dead
    await queue.enqueue("run_job", {"job_id": str(job.id)})
    attempts = []
    for _ in range(3):  # three workers die without heartbeat: the lease expires each time
        claimed = await queue.claim(["run_job"], "dead-worker")
        assert claimed is not None
        attempts.append(claimed.attempt)
        sim.advance(121)
    assert attempts == [1, 2, 3]
    assert await queue.claim(["run_job"], "w2") is None
    failed = await h.job(job.id)
    assert failed.status is JobStatus.FAILED
    assert failed.error == "worker_crashed: 3 attempts"


async def test_shutdown_releases_without_attempt(sim: SimClock) -> None:
    h = Harness.build(sim)
    h.collector.script["c2"] = [Delay(1000, clean())]
    job = await h.create()
    queue = MemoryQueue(sim)
    registry = TaskRegistry()
    registry.register("run_job", run_job_handler(h.runner), max_attempts=3, slot="job")
    await queue.enqueue("run_job", {"job_id": str(job.id)}, dedup_key=f"run_job:{job.id}")
    worker = Worker(queue, registry, sim, Settings(), "w1")
    await drive(worker, lambda: bool(h.collector.calls_for("c2")), sim)
    stored = await h.job(job.id)
    assert stored.status is JobStatus.RUNNING
    assert (await h.statuses(job.id))["c2"] is CellStatus.PENDING
    row = queue.rows[1]
    assert (row.status, row.attempts) == ("ready", 0)
    assert h.collector.cancelled == ["c2"]


async def test_worker_runs_recovery_and_maintenance(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()  # PENDING without a task in this queue: repaired at start
    queue = MemoryQueue(sim)
    health = InMemoryHealthRepo()
    ticks: list[datetime] = []

    async def chore() -> None:
        ticks.append(sim.now())

    maintenance = Maintenance(
        h.deps.jobs, queue, health, sim, Settings(), "w1", chores=(("probe", chore),)
    )
    registry = TaskRegistry()
    registry.register("run_job", run_job_handler(h.runner), max_attempts=3, slot="job")
    worker = Worker(queue, registry, sim, Settings(), "w1", maintenance)
    await drive(worker, lambda: len(ticks) >= 2, sim)
    assert (await h.job(job.id)).status is JobStatus.COMPLETED
    assert "w1" in health.heartbeats
    assert len(ticks) >= 2
