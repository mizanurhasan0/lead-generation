"""Every transition of the job state machine (06 A2) through ``JobService`` and ``JobRunner``."""

import pytest

from leadatlas.domain import (
    Conflict,
    JobId,
    JobStatus,
    NotFound,
    PageRequest,
    QueueError,
    StopReason,
)
from leadatlas.jobs.queue import ClaimedTask
from leadatlas.jobs.service import run_job_key
from leadatlas.jobs.tasks import job_dead_letter
from tests.fakes import QueuedTask
from tests.integration.pipeline.fakes import Delay, clean
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import SimClock

UNKNOWN = JobId(__import__("uuid").UUID(int=999))


async def test_create_is_pending_and_enqueued_once(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    assert job.status is JobStatus.PENDING
    assert h.queue.enqueued == [
        QueuedTask("run_job", {"job_id": str(job.id)}, run_job_key(job.id), None)
    ]
    assert h.signals.published[-1].data["status"] == "pending"


async def test_pending_to_running_to_completed(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.run()
    assert job.status is JobStatus.COMPLETED
    assert job.started_at is not None
    assert job.finished_at is not None
    statuses = [s.data["status"] for s in h.signals.published if s.type.value == "status"]
    assert statuses == ["pending", "running", "completed"]


async def test_pending_to_cancelled_then_task_is_noop(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    cancelled = await h.service.cancel(job.id)
    assert cancelled.status is JobStatus.CANCELLED
    assert cancelled.stop_reason is StopReason.CANCELLED
    await h.runner.run(job.id)
    assert (await h.job(job.id)).status is JobStatus.CANCELLED


async def test_running_cancel_requests_and_runner_finishes(sim: SimClock) -> None:
    h = Harness.build(sim)
    h.collector.script["c0"] = [Delay(100, clean())]
    job = await h.create()
    run = __import__("asyncio").ensure_future(h.runner.run(job.id))
    await sim.sleep(10)
    still = await h.service.cancel(job.id)
    assert still.status is JobStatus.RUNNING
    await run
    assert (await h.job(job.id)).status is JobStatus.CANCELLED


async def test_running_to_failed_and_resume(sim: SimClock) -> None:
    h = Harness.build(sim)
    h.planner.raise_on_plan = RuntimeError("boom")
    job = await h.run()
    assert job.status is JobStatus.FAILED
    h.planner.raise_on_plan = None
    resumed = await h.service.resume(job.id)
    assert resumed.status is JobStatus.PENDING
    assert resumed.error is None
    assert len(h.queue.enqueued) == 1  # dedup key already used by the fake queue
    assert len(h.queue.deduplicated) == 1
    await h.runner.run(job.id)
    assert (await h.job(job.id)).status is JobStatus.COMPLETED


async def test_running_to_partial_and_resume(sim: SimClock) -> None:
    h = Harness.build(sim)
    h.collector.script["c0"] = [RuntimeError("bug"), clean()]
    job = await h.run()
    assert job.status is JobStatus.PARTIAL
    await h.service.resume(job.id)
    await h.runner.run(job.id)
    assert (await h.job(job.id)).status is JobStatus.COMPLETED


async def test_running_to_running_on_recovery(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    await h.deps.jobs.transition(
        job.id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING
    )
    await h.deps.jobs.add_cells(job.id, "dentist", (await h.initial_cells())[:1])
    await h.deps.jobs.claim_next_cell(job.id)
    await h.runner.run(job.id)  # a RUNNING job is continued, not restarted
    assert (await h.job(job.id)).status is JobStatus.COMPLETED


async def test_cancelled_resume_clears_cancel_flag(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    await h.service.cancel(job.id)
    resumed = await h.service.resume(job.id)
    assert resumed.stop_reason is None
    assert await h.deps.jobs.is_cancel_requested(job.id) is False


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED])
async def test_cancel_terminal_conflict(sim: SimClock, status: JobStatus) -> None:
    h = Harness.build(sim)
    job = await h.create()
    h.force_status(job.id, status)
    with pytest.raises(Conflict):
        await h.service.cancel(job.id)


@pytest.mark.parametrize("status", [JobStatus.PENDING, JobStatus.RUNNING, JobStatus.COMPLETED])
async def test_resume_conflicts(sim: SimClock, status: JobStatus) -> None:
    h = Harness.build(sim)
    job = await h.create()
    h.force_status(job.id, status)
    with pytest.raises(Conflict):
        await h.service.resume(job.id)


async def test_resume_guard_lost_is_conflict(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    h.force_status(job.id, JobStatus.FAILED)

    async def lost(job_id: JobId) -> bool:
        del job_id
        return False

    h.deps.jobs.prepare_resume = lost  # type: ignore[method-assign]  # simulate a lost race
    with pytest.raises(Conflict):
        await h.service.resume(job.id)


async def test_unknown_job_not_found_and_missing_run_noop(sim: SimClock) -> None:
    h = Harness.build(sim)
    with pytest.raises(NotFound):
        await h.service.get(UNKNOWN)
    with pytest.raises(NotFound):
        await h.service.cancel(UNKNOWN)
    with pytest.raises(NotFound):
        await h.service.cells(UNKNOWN)
    await h.runner.run(UNKNOWN)
    assert h.collector.calls == []


async def test_list_cells_and_estimate(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.run()
    page = await h.service.list(PageRequest(limit=10))
    assert [j.id for j in page.items] == [job.id]
    assert len(await h.service.cells(job.id)) == 9
    estimate = await h.service.estimate(spec())
    assert estimate.cells == 9


async def test_enqueue_failure_keeps_job_pending(sim: SimClock) -> None:
    h = Harness.build(sim)

    async def broken(*args: object, **kw: object) -> None:
        del args, kw
        msg = "queue down"
        raise QueueError(msg)

    h.queue.enqueue = broken  # type: ignore[method-assign]  # simulate a queue outage
    job = await h.create()
    assert job.status is JobStatus.PENDING


async def test_dead_letter_fails_running_job(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    await h.deps.jobs.transition(
        job.id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING
    )
    hook = job_dead_letter(h.deps.jobs, h.deps.signals)
    await hook(ClaimedTask(1, "run_job", {"job_id": str(job.id)}, 4, None, 3))
    failed = await h.job(job.id)
    assert failed.status is JobStatus.FAILED
    assert failed.error == "worker_crashed: 3 attempts"
    await hook(ClaimedTask(2, "run_job", {"job_id": "nope"}, 4, None, 3))  # ignored
    assert (await h.service.resume(job.id)).status is JobStatus.PENDING
