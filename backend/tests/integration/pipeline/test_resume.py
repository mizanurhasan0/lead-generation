"""Crash recovery and resume without duplicates (06 A6, C3 fault injection)."""

import random
from typing import Any

import pytest

from leadatlas.domain import CellStatus, Job, JobId, JobStatus
from tests.fakes.repos import MemoryStore, in_memory_repositories
from tests.integration.pipeline.fakes import ScriptCollector, clean, places_for
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import SimClock

KILL_POINTS = 50


class Crash(BaseException):
    """Stands in for ``kill -9``: no handler in the runner catches it, so no cleanup runs."""


class Crashing:
    """Delegates to a repository and raises ``Crash`` at the n-th awaited call (shared count)."""

    def __init__(self, inner: Any, counter: dict[str, int], *, at: int | None) -> None:
        self._inner = inner
        self._counter = counter
        self._at = at
        self.resets: list[int] = []

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._inner, name)
        if name in {"stream", "search"} or not callable(target):
            return target

        async def call(*args: Any, **kw: Any) -> Any:
            self._counter["n"] += 1
            if self._at is not None and self._counter["n"] == self._at:
                raise Crash
            result = await target(*args, **kw)
            if name == "reset_running_cells":
                self.resets.append(result)
            return result

        return call


def collector_for(sim: SimClock) -> ScriptCollector:
    return ScriptCollector(sim, default=lambda q: clean(*places_for(q.cell, 3)))


async def saturate_c5(h: Harness) -> None:
    cell5 = (await h.initial_cells())[5]
    h.collector.script["c5"] = [clean(*places_for(cell5, 20), saturated=True)]


def build(sim: SimClock, crash_at: int | None) -> tuple[Harness, Crashing, dict[str, int]]:
    counter = {"n": 0}
    repos = in_memory_repositories(sim, MemoryStore())
    jobs = Crashing(repos.jobs, counter, at=crash_at)
    businesses = Crashing(repos.businesses, counter, at=crash_at)
    h = Harness.build(
        sim, collector=collector_for(sim), repos=repos, jobs=jobs, businesses=businesses
    )
    return h, jobs, counter


async def stored(h: Harness, job_id: JobId) -> Job:
    """The job row, read through the real repository and not through the crashing wrapper."""
    job = await h.repos.jobs.get(job_id)
    assert job is not None
    return job


async def run_to_end(h: Harness, job_id: JobId) -> None:
    """Run ``job_id`` again, absorbing the crash, until the job leaves ``RUNNING``."""
    for _ in range(3):
        try:
            await h.runner.run(job_id)
        except (Crash, BaseExceptionGroup):
            continue
        if (await stored(h, job_id)).status is not JobStatus.RUNNING:
            return


def rows(store: MemoryStore) -> tuple[int, int, int, int]:
    return (
        len(store.businesses),
        len(store.results),
        sum(len(c) for c in store.cells.values()),
        len(store.scores),
    )


async def test_resume_after_crash(sim: SimClock) -> None:
    h, jobs, _ = build(sim, None)
    cell3 = (await h.initial_cells())[3]
    h.collector.script["c3"] = [Crash(), clean(*places_for(cell3, 3))]
    job = await h.create()
    with pytest.raises((Crash, BaseExceptionGroup)):
        await h.runner.run(job.id)
    assert (await h.job(job.id)).status is JobStatus.RUNNING
    assert (await h.statuses(job.id))["c3"] is CellStatus.RUNNING
    await h.runner.run(job.id)
    assert jobs.resets == [0, 1, 0]  # start, restart (releases the crashed cell), finish
    for cell_id in ("c0", "c1", "c2"):
        assert len(h.collector.calls_for(cell_id)) == 1
    assert rows(h.store) == (27, 27, 9, 27)
    assert (await h.job(job.id)).status is JobStatus.COMPLETED


async def test_crash_between_add_children_and_split(sim: SimClock) -> None:
    counter = {"n": 0}
    repos = in_memory_repositories(sim, MemoryStore())

    class CrashOnSplit(Crashing):
        crashed = False

        def __getattr__(self, name: str) -> Any:
            if name != "finish_cell":
                return super().__getattr__(name)

            async def finish(*args: Any, **kw: Any) -> None:
                if args[3] is CellStatus.SPLIT and not CrashOnSplit.crashed:
                    CrashOnSplit.crashed = True
                    raise Crash
                await self._inner.finish_cell(*args, **kw)

            return finish

    h = Harness.build(
        sim,
        collector=collector_for(sim),
        repos=repos,
        jobs=CrashOnSplit(repos.jobs, counter, at=None),
    )
    await saturate_c5(h)
    job = await h.create(spec(grid={"max_cells": 13}))  # the split uses the whole cell budget
    with pytest.raises((Crash, BaseExceptionGroup)):
        await h.runner.run(job.id)
    assert len(h.store.cells[job.id]) == 13  # children added, parent still RUNNING
    await h.runner.run(job.id)
    done = await h.job(job.id)
    assert done.status is JobStatus.COMPLETED
    assert done.progress.cells_total == 13
    assert done.progress.cells_truncated == 0
    assert len(h.store.cells[job.id]) == 13
    parent = next(r for r in await h.deps.jobs.list_cells(job.id) if str(r.cell.id) == "c5")
    assert parent.status is CellStatus.SPLIT
    assert parent.truncated_reason is None


async def test_kill_at_random_points_never_duplicates(sim: SimClock) -> None:
    clean_run, _, counter = build(sim, None)
    await saturate_c5(clean_run)
    created = await clean_run.create()  # awaited call 1 of the wrapper, made by the test itself
    await clean_run.runner.run(created.id)
    reference = await stored(clean_run, created.id)
    assert reference.status is JobStatus.COMPLETED
    expected = rows(clean_run.store)
    # Calls 2..n are the runner's own awaits. A kill point must land in the runner: one that
    # lands in a read the test makes itself crashes the test, not the job.
    rnd = random.Random(42)  # noqa: S311 - reproducible kill points, not secrets
    points = sorted(rnd.sample(range(2, counter["n"] + 1), KILL_POINTS))
    for point in points:
        h, _, _ = build(sim, point)
        await saturate_c5(h)
        job = await h.create()
        await run_to_end(h, job.id)
        final = await stored(h, job.id)
        assert final.status is JobStatus.COMPLETED, point
        assert rows(h.store) == expected, point
