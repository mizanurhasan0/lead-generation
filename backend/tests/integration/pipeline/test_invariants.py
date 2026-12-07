"""Honest statuses over random collector scripts (06 C3 property test)."""

import random

from leadatlas.domain import (
    Cell,
    CellStatus,
    FormatChanged,
    JobStatus,
)
from tests.integration.pipeline.fakes import (
    Delay,
    ScriptCollector,
    Step,
    blocked,
    clean,
    places_for,
)
from tests.integration.pipeline.harness import Harness, make_settings, spec
from tests.integration.pipeline.simclock import SimClock

SCRIPTS = 40
FINAL_CELLS = frozenset({CellStatus.DONE, CellStatus.SPLIT})


def random_step(rnd: random.Random, sim: SimClock, cell: Cell) -> Step:
    roll = rnd.random()
    if roll < 0.45:
        return clean(*places_for(cell, rnd.randint(0, 4)))
    if roll < 0.55:
        return clean(*places_for(cell, 6), saturated=True)
    if roll < 0.75:
        return blocked(sim.now(), *places_for(cell, rnd.randint(0, 2)))
    if roll < 0.85:
        return RuntimeError("collector bug")
    if roll < 0.90:
        return FormatChanged("unreadable")
    return Delay(rnd.choice([5.0, 50.0, 500.0]), clean(*places_for(cell, 1)))


async def run_script(sim: SimClock, seed: int) -> None:
    rnd = random.Random(seed)  # noqa: S311 - reproducible test scripts, not secrets
    settings = make_settings(block_retry_waits_s=(1.0, 2.0))
    collector = ScriptCollector(sim)
    h = Harness.build(sim, settings=settings, collector=collector)
    for cell in await h.initial_cells():
        children = h.planner.split(cell)
        for target in (cell, *children):
            steps = [random_step(rnd, sim, target) for _ in range(rnd.randint(1, 3))]
            collector.script[str(target.id)] = steps
    max_results = rnd.choice([None, None, 5, 15])
    job = await h.run(spec(max_results=max_results, max_duration_s=rnd.choice([60, 3600])))
    statuses = set((await h.statuses(job.id)).values())
    assert (job.stop_reason is not None) == (
        job.status in {JobStatus.PARTIAL, JobStatus.CANCELLED}
    ), seed
    assert (job.error is not None) == (job.status is JobStatus.FAILED), seed
    if job.status is JobStatus.COMPLETED:
        assert statuses <= FINAL_CELLS, seed
    if not statuses <= FINAL_CELLS:
        assert job.status is not JobStatus.COMPLETED, seed
    assert job.status is not JobStatus.FAILED, seed  # no invariant breach, no crash
    assert CellStatus.RUNNING not in statuses, seed


async def test_no_silent_success_over_random_scripts(sim: SimClock) -> None:
    for seed in range(SCRIPTS):
        await run_script(sim, seed)
