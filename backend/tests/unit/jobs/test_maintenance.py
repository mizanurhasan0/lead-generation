"""Startup recovery and the maintenance tick (06 A6)."""

from leadatlas.domain import CellStatus, JobStatus, Settings
from leadatlas.jobs.maintenance import Maintenance
from leadatlas.jobs.service import run_job_key
from tests.fakes import InMemoryHealthRepo
from tests.integration.pipeline.harness import Harness
from tests.integration.pipeline.simclock import SimClock
from tests.unit.jobs.memqueue import MemoryQueue


def maintenance(h: Harness, queue: MemoryQueue, **settings: object) -> Maintenance:
    cfg = Settings.model_validate(settings)
    return Maintenance(h.deps.jobs, queue, InMemoryHealthRepo(), h.clock, cfg, "me")


async def test_recover_on_start(sim: SimClock) -> None:
    h = Harness.build(sim)
    queue = MemoryQueue(sim)
    running = await h.create()
    await h.deps.jobs.transition(
        running.id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING
    )
    await h.deps.jobs.add_cells(running.id, "dentist", await h.initial_cells())
    await h.deps.jobs.claim_next_cell(running.id)
    pending = await h.create()
    live = await h.create()
    await queue.enqueue("run_job", {"job_id": str(live.id)}, dedup_key=run_job_key(live.id))
    await queue.enqueue("run_export", {})
    await queue.claim(["run_export"], "old-worker")  # an orphaned lease of a dead process
    enqueued = await maintenance(h, queue).recover_on_start()
    assert enqueued == 2
    keys = {r.dedup_key for r in queue.by_task("run_job")}
    assert keys == {run_job_key(running.id), run_job_key(pending.id), run_job_key(live.id)}
    assert (await h.statuses(running.id))["c0"] is CellStatus.PENDING
    assert queue.by_task("run_export")[0].status == "ready"


async def test_periodic_repair_waits_for_young_pending_jobs(sim: SimClock) -> None:
    h = Harness.build(sim)
    queue = MemoryQueue(sim)
    job = await h.create()
    chores = maintenance(h, queue, queue_single_worker=False)
    assert await chores.repair() == 0
    sim.advance(31)
    assert await chores.repair() == 1
    assert await chores.repair() == 0  # now it has a live task
    assert queue.by_task("run_job")[0].dedup_key == run_job_key(job.id)


async def test_tick_runs_every_chore_despite_failures(sim: SimClock) -> None:
    h = Harness.build(sim)
    queue = MemoryQueue(sim)
    await queue.enqueue("run_export", {})
    claimed = await queue.claim(["run_export"], "me")
    assert claimed is not None
    await queue.complete(claimed.id, "me", attempt=claimed.attempt)
    ran: list[str] = []

    async def broken() -> None:
        ran.append("broken")
        msg = "chore bug"
        raise RuntimeError(msg)

    async def fine() -> None:
        ran.append("fine")

    m = maintenance(h, queue, queue_done_retention_s=10)
    m.chores = (("broken", broken), ("fine", fine))
    sim.advance(11)
    await m.tick()
    assert ran == ["broken", "fine"]
    assert queue.rows == {}  # purged
    assert "me" in m.health.heartbeats  # type: ignore[attr-defined]  # InMemoryHealthRepo
