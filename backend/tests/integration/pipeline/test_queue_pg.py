"""``PgTaskQueue`` against PostgreSQL: the queue contract tests of 06 C2 group Q (marker ``db``)."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest

from leadatlas.domain import JobStatus, QueueError, StorageError
from leadatlas.jobs import PgTaskQueue
from leadatlas.jobs.queue import ClaimedTask
from leadatlas.jobs.tasks import job_dead_letter
from leadatlas.storage import build_repositories
from leadatlas.storage.db import Database
from tests.fakes import FakeClock, FakeRng, InMemoryJobSignals
from tests.fakes.factories import make_job_spec
from tests.integration.db.pg import make_settings

pytestmark = pytest.mark.db

ATTEMPTS = {"run_job": 3, "run_canary": 1}


@pytest.fixture
async def queue(db: Database, clock: FakeClock) -> AsyncIterator[PgTaskQueue]:
    """A queue on the truncated test database with a 120 s lease."""
    yield PgTaskQueue(
        db, clock, visibility_timeout_s=120, max_attempts=lambda name: ATTEMPTS.get(name, 3)
    )


async def claim(queue: PgTaskQueue, worker: str = "w1") -> ClaimedTask | None:
    return await queue.claim(["run_job", "run_export", "run_canary"], worker)


async def test_enqueue_dedup_ready(queue: PgTaskQueue) -> None:
    await queue.enqueue("run_job", {"job_id": "a"}, dedup_key="run_job:a")
    await queue.enqueue("run_job", {"job_id": "a"}, dedup_key="run_job:a")
    await queue.enqueue("run_export", {"export_id": "x"})
    stats = await queue.stats()
    assert stats.ready == {"run_job": 1, "run_export": 1}
    assert stats.oldest_ready_age_s == 0.0


async def test_enqueue_while_running_waits(queue: PgTaskQueue) -> None:
    await queue.enqueue("run_job", {"n": 1}, dedup_key="run_job:a")
    first = await claim(queue)
    assert first is not None
    await queue.enqueue("run_job", {"n": 2}, dedup_key="run_job:a")
    assert await claim(queue, "w2") is None  # never two runs of one key at the same time
    await queue.complete(first.id, "w1", attempt=first.attempt)
    second = await claim(queue, "w2")
    assert second is not None
    assert second.payload == {"n": 2}


async def test_two_workers_claim_distinct_tasks(queue: PgTaskQueue) -> None:
    for n in range(2):
        await queue.enqueue("run_export", {"n": n})
    got = await asyncio.gather(claim(queue, "w1"), claim(queue, "w2"))
    ids = [t.id for t in got if t is not None]
    assert len(set(ids)) == 2
    assert await claim(queue, "w3") is None


async def test_concurrent_claims_of_one_task(queue: PgTaskQueue) -> None:
    await queue.enqueue("run_job", {}, dedup_key="run_job:z")
    got = await asyncio.gather(*(claim(queue, f"w{i}") for i in range(4)))
    assert sum(1 for t in got if t is not None) == 1


async def test_lease_expiry_redelivers(queue: PgTaskQueue, clock: FakeClock) -> None:
    await queue.enqueue("run_job", {}, dedup_key="run_job:a")
    first = await claim(queue, "w1")
    assert first is not None
    assert first.attempt == 1
    clock.advance(100)
    assert await queue.heartbeat(first.id, "w1", attempt=first.attempt)  # lease now ends at t = 220
    clock.advance(21)
    assert await claim(queue, "w2") is None  # the extended lease still holds at t = 121
    assert await queue.has_live("run_job:a")
    clock.advance(100)
    assert not await queue.has_live("run_job:a")
    again = await claim(queue, "w2")
    assert again is not None
    assert again.attempt == 2
    assert not await queue.heartbeat(first.id, "w1", attempt=first.attempt)  # the old lease is lost


async def stolen(queue: PgTaskQueue, clock: FakeClock) -> ClaimedTask:
    """w1 claims a task, its lease expires, and w2 now holds it."""
    await queue.enqueue("run_job", {"job_id": "a"}, dedup_key="run_job:a")
    first = await claim(queue, "w1")
    assert first is not None
    clock.advance(121)
    second = await claim(queue, "w2")
    assert second is not None
    assert second.id == first.id
    return second


async def assert_w2_still_owns(queue: PgTaskQueue, task: ClaimedTask) -> None:
    assert await claim(queue, "w3") is None
    assert await queue.heartbeat(task.id, "w2", attempt=task.attempt)
    await queue.complete(task.id, "w2", attempt=task.attempt)
    assert (await queue.stats()).running == {}


async def test_stale_release_cannot_free_another_workers_lease(
    queue: PgTaskQueue, clock: FakeClock
) -> None:
    task = await stolen(queue, clock)
    await queue.release(task.id, "w1", attempt=task.attempt)
    await assert_w2_still_owns(queue, task)


async def test_stale_complete_is_ignored(queue: PgTaskQueue, clock: FakeClock) -> None:
    task = await stolen(queue, clock)
    await queue.complete(task.id, "w1", attempt=task.attempt)
    assert (await queue.stats()).running == {"run_job": 1}
    await assert_w2_still_owns(queue, task)


async def test_stale_fail_is_ignored(queue: PgTaskQueue, clock: FakeClock) -> None:
    task = await stolen(queue, clock)
    hooked: list[int] = []

    async def hook(claimed: ClaimedTask) -> None:
        hooked.append(claimed.id)

    queue.dead_letter = hook
    await queue.fail(task.id, "w1", "late failure", attempt=task.attempt)
    await queue.fail(task.id, "w1", "late failure", attempt=task.attempt, retry=False)
    assert hooked == []  # the dead-letter hook resets a job's cells: never for a stale worker
    assert (await queue.stats()).dead_24h == 0
    assert (await queue.stats()).ready == {}  # the retry did not go back to ready either
    await assert_w2_still_owns(queue, task)


async def test_same_worker_reclaim_fences_on_the_attempt(
    queue: PgTaskQueue, clock: FakeClock
) -> None:
    """w1 re-claims its own expired row; attempt 1's late outcome must not touch attempt 2."""
    await queue.enqueue("run_job", {"job_id": "a"}, dedup_key="run_job:a")
    first = await claim(queue, "w1")
    assert first is not None
    clock.advance(121)
    second = await claim(queue, "w1")
    assert second is not None
    assert (second.id, second.attempt) == (first.id, 2)
    await queue.fail(first.id, "w1", "attempt 1 cleanup failed", attempt=first.attempt)
    await queue.complete(first.id, "w1", attempt=first.attempt)
    await queue.release(first.id, "w1", attempt=first.attempt)
    assert (await queue.stats()).running == {"run_job": 1}
    assert await claim(queue, "w3") is None
    assert await queue.heartbeat(second.id, "w1", attempt=second.attempt)
    await queue.complete(second.id, "w1", attempt=second.attempt)
    assert (await queue.stats()).running == {}


async def test_max_attempts_dead_marks_job_failed(
    db: Database, queue: PgTaskQueue, clock: FakeClock
) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng(seed=1))
    job = await repos.jobs.create(make_job_spec(), None)
    await repos.jobs.transition(
        job.id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING
    )
    queue.dead_letter = job_dead_letter(repos.jobs, InMemoryJobSignals())
    await queue.enqueue("run_job", {"job_id": str(job.id)}, dedup_key=f"run_job:{job.id}")
    for attempt in (1, 2, 3):
        task = await claim(queue)
        assert task is not None
        assert task.attempt == attempt
        clock.advance(121)  # the worker died: no heartbeat, the lease expires
    assert await claim(queue) is None
    failed = await repos.jobs.get(job.id)
    assert failed is not None
    assert failed.status is JobStatus.FAILED
    assert failed.error == "worker_crashed: 3 attempts"
    assert (await queue.stats()).dead_24h == 1


async def test_fail_backoff(queue: PgTaskQueue, clock: FakeClock) -> None:
    await queue.enqueue("run_job", {}, dedup_key="run_job:b")
    dead: list[int] = []

    async def hook(task: ClaimedTask) -> None:
        dead.append(task.id)

    queue.dead_letter = hook
    for wait in (30, 60):
        task = await claim(queue)
        assert task is not None
        await queue.fail(task.id, "w1", "RuntimeError: boom https://u:pw@h/", attempt=task.attempt)
        clock.advance(wait - 1)
        assert await claim(queue) is None
        clock.advance(1)
    task = await claim(queue)
    assert task is not None
    assert task.attempt == 3
    await queue.fail(task.id, "w1", "again", attempt=task.attempt)
    assert dead == [task.id]


async def test_fail_without_retry_is_dead(queue: PgTaskQueue) -> None:
    await queue.enqueue("run_export", {"bad": True})
    task = await claim(queue)
    assert task is not None
    await queue.fail(task.id, "w1", "invalid payload", attempt=task.attempt, retry=False)
    assert await claim(queue) is None
    assert (await queue.stats()).dead_24h == 1


async def test_shutdown_release_without_attempt(queue: PgTaskQueue) -> None:
    await queue.enqueue("run_job", {}, dedup_key="run_job:c")
    task = await claim(queue)
    assert task is not None
    await queue.release(task.id, "w1", attempt=task.attempt)
    again = await claim(queue)
    assert again is not None
    assert again.attempt == 1
    await queue.enqueue("run_job", {}, dedup_key="run_job:c")  # a duplicate now waits
    await queue.release(
        again.id, "w1", attempt=again.attempt
    )  # the released row would collide: it becomes done
    assert (await queue.stats()).ready == {"run_job": 1}


async def test_release_orphans(queue: PgTaskQueue) -> None:
    await queue.enqueue("run_job", {}, dedup_key="run_job:d")
    await queue.enqueue("run_export", {})
    await claim(queue, "old")
    await claim(queue, "old")
    assert await queue.release_orphans("new") == 2
    assert (await queue.stats()).ready == {"run_job": 1, "run_export": 1}
    task = await claim(queue, "new")
    assert task is not None
    assert task.attempt == 2  # the crashed attempt counts


async def test_canary_single_attempt_and_delay(queue: PgTaskQueue, clock: FakeClock) -> None:
    await queue.enqueue("run_canary", {"mode": "fast"}, dedup_key="run_canary:fast", delay_s=60)
    assert await claim(queue) is None
    clock.advance(60)
    task = await claim(queue)
    assert task is not None
    assert task.max_attempts == 1


async def test_purge_done(queue: PgTaskQueue, clock: FakeClock) -> None:
    await queue.enqueue("run_export", {})
    task = await claim(queue)
    assert task is not None
    await queue.complete(task.id, "w1", attempt=task.attempt)
    assert await queue.purge_done(clock.now() - timedelta(seconds=1)) == 0
    clock.advance(10)
    assert await queue.purge_done(clock.now()) == 1


async def test_storage_errors_become_queue_errors(db: Database, clock: FakeClock) -> None:
    class Broken(Database):
        async def run(self, *args: object, **kw: object) -> object:  # type: ignore[override]  # stub
            del args, kw
            msg = "database error (sqlstate 08006)"
            raise StorageError(msg)

    broken = PgTaskQueue(
        Broken(db.engine, clock=clock, rng=FakeRng()), clock, visibility_timeout_s=1
    )
    with pytest.raises(QueueError):
        await broken.enqueue("run_job", {})
