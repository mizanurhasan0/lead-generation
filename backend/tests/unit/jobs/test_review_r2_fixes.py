"""Regression test for the R2 independent review (finding 1): a claim followed at once by a
shutdown must not run its handler after the worker has stopped."""

from collections.abc import Mapping

from leadatlas.domain import JsonValue, Settings
from leadatlas.jobs import TaskRegistry, Worker
from leadatlas.jobs.queue import ClaimedTask
from tests.integration.pipeline.simclock import SimClock
from tests.unit.jobs.memqueue import MemoryQueue


async def test_handler_never_starts_after_shutdown_follows_a_claim(sim: SimClock) -> None:
    queue = MemoryQueue(sim)
    started: list[int] = []

    async def handler(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        del payload
        started.append(task.id)
        await sim.sleep(10_000)

    registry = TaskRegistry()
    registry.register("probe", handler, max_attempts=3, slot="aux")
    await queue.enqueue("probe", {}, dedup_key="probe:1")
    worker = Worker(queue, registry, sim, Settings(), "w1")
    assert await worker.claim_once() == 1
    await worker.shutdown()  # no yield between the claim and the shutdown
    await sim.sleep(20_000)
    assert started == []
    assert queue.rows[1].status != "running"  # handed back, not stuck with the dead worker


async def test_a_stale_attempts_heartbeat_cannot_extend_the_current_lease(sim: SimClock) -> None:
    """R2 finding 2: the heartbeat is fenced on the attempt that holds the lease."""
    queue = MemoryQueue(sim)
    await queue.enqueue("probe", {}, dedup_key="probe:2")
    claimed = await queue.claim(["probe"], "w1")
    assert claimed is not None and claimed.attempt == 1
    assert not await queue.heartbeat(claimed.id, "w1", attempt=2)  # a different attempt
    assert await queue.heartbeat(claimed.id, "w1", attempt=1)  # the holder's own attempt
