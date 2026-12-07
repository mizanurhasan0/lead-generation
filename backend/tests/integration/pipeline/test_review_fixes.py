"""Regression tests for the T2.2 review findings (M1, m1, m3, m4) and its minor fixes (F1, F2).

The port implementations that fail, wait or yield live in ``faults.py``. The lost-lease
scenarios of M2c run through the real worker in ``tests/unit/jobs/test_lease.py``.
"""

import asyncio
import dataclasses
from typing import Any

import pytest

from leadatlas.domain import CellStatus, FailureCause, JobStage, JobStatus, StopReason
from tests.fakes import FakeCircuitBreaker
from tests.fakes.repos import MemoryStore, in_memory_repositories
from tests.integration.pipeline.fakes import Delay, ScriptCollector, blocked, clean, places_for
from tests.integration.pipeline.faults import (
    CancelOnDone,
    FailingBusinesses,
    FailingDrift,
    FailingFinish,
    GatedBusinesses,
    SlowScores,
    YieldingBusinesses,
    YieldingProfiles,
)
from tests.integration.pipeline.harness import Harness, make_settings, spec
from tests.integration.pipeline.simclock import SimClock


def two_per_cell(sim: SimClock) -> ScriptCollector:
    return ScriptCollector(sim, default=lambda q: clean(*places_for(q.cell, 2)))


def with_failing_drift(h: Harness) -> None:
    """Make every drift write of ``h`` fail."""
    drift: Any = FailingDrift(h.deps.drift)
    h.deps = dataclasses.replace(h.deps, drift=drift)


async def test_score_runs_after_hard_deadline_stop(sim: SimClock) -> None:
    collector = two_per_cell(sim)
    h = Harness.build(sim, collector=collector)
    h.deps = dataclasses.replace(h.deps, score_profiles=YieldingProfiles(h.deps.score_profiles))
    collector.script["c3"] = [Delay(10_000, clean())]
    job = await h.run(spec(max_duration_s=100))
    assert collector.cancelled == ["c3"]  # the hard stop did happen
    assert job.stop_reason is StopReason.MAX_DURATION
    assert len(h.store.scores) == 6


@pytest.mark.parametrize("save_s", [20, 60])
async def test_deadline_inside_scoring_is_partial_and_scores_every_lead(
    sim: SimClock, save_s: float
) -> None:
    """The deadline is watched while scoring: the job is ``PARTIAL(MAX_DURATION)`` and scoring
    still writes every score, also when it outlasts the stop grace (60 s > 10 s + 30 s)."""
    h = Harness.build(sim, collector=two_per_cell(sim))
    scores: Any = SlowScores(h.deps.scores, sim, save_s)
    h.deps = dataclasses.replace(h.deps, scores=scores)
    job = await h.run(spec(max_duration_s=10))
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.MAX_DURATION
    assert len(h.store.scores) == 18


async def test_cancel_during_the_final_flush_ends_cancelled(sim: SimClock) -> None:
    h = Harness.build(sim, collector=two_per_cell(sim))
    jobs: Any = CancelOnDone(h.deps.jobs)
    h.deps = dataclasses.replace(h.deps, jobs=jobs)
    job = await h.run()
    assert (job.status, job.stop_reason) == (JobStatus.CANCELLED, StopReason.CANCELLED)
    assert job.progress.stage is JobStage.SCORING  # a cancelled job's stage stays where it stopped


async def test_breaker_outcome_recorded_before_ingest_fails(sim: SimClock) -> None:
    repos = in_memory_repositories(sim, MemoryStore())
    collector = ScriptCollector(sim)
    breaker = FakeCircuitBreaker()
    bad = {f"P-c0-{i}" for i in range(3)} | {f"P-c1-{i}" for i in range(3)}
    h = Harness.build(
        sim,
        settings=make_settings(block_retry_waits_s=()),
        collector=collector,
        repos=repos,
        breaker=breaker,
        businesses=FailingBusinesses(repos.businesses, bad),
    )
    c0, c1 = (await h.initial_cells())[:2]
    collector.script["c0"] = [blocked(sim.now(), *places_for(c0, 3))]
    collector.script["c1"] = [clean(*places_for(c1, 3))]
    job = await h.run()
    statuses = await h.statuses(job.id)
    assert statuses["c0"] is CellStatus.FAILED
    assert statuses["c1"] is CellStatus.FAILED
    assert breaker.failures == [("google.search", FailureCause.CAPTCHA)]
    assert len(breaker.successes) == 8  # c1 and the seven clean cells
    assert len(h.health.block_events) == 1


async def test_budget_exact_with_concurrent_cells(sim: SimClock) -> None:
    """Three collect workers link their first place at the same moment; only one may."""
    repos = in_memory_repositories(sim, MemoryStore())
    h = Harness.build(
        sim,
        settings=make_settings(google_search_concurrency=3),
        collector=two_per_cell(sim),
        repos=repos,
        businesses=YieldingBusinesses(repos.businesses),
    )
    # No clock delay in the script: SimClock wakes sleepers one at a time, so an overlap has to
    # come from the repository that really yields.
    job = await h.run(spec(max_results=1))
    assert (await h.deps.jobs.get_counts(job.id)).results_in_area == 1  # never 2 or 3
    assert job.stop_reason is StopReason.MAX_RESULTS


async def test_slot_freed_by_a_failed_place_is_still_available(sim: SimClock) -> None:
    """A reservation another worker holds is not a used-up budget: nobody drops places for it."""
    repos = in_memory_repositories(sim, MemoryStore())
    held = ("P-c0-0", "P-c1-0", "P-c0-1")
    businesses = GatedBusinesses(repos.businesses, hold=held, bad=frozenset({"P-c0-1"}))
    h = Harness.build(
        sim,
        settings=make_settings(google_search_concurrency=2),
        collector=ScriptCollector(sim),
        repos=repos,
        businesses=businesses,
    )
    c0, c1 = (await h.initial_cells())[:2]
    h.collector.script["c0"] = [clean(*places_for(c0, 2))]
    h.collector.script["c1"] = [clean(*places_for(c1, 3))]
    job = await h.create(spec(max_results=3))
    run = asyncio.ensure_future(h.runner.run(job.id))
    await businesses.release(sim, "P-c0-0")  # worker 1 links its first place, holds a slot
    await businesses.release(sim, "P-c1-0")  # worker 2 links its first, then needs one more
    await businesses.release(sim, "P-c0-1")  # that slot was a bad place's: it is free again
    await run
    counts = await h.deps.jobs.get_counts(job.id)
    assert counts.results_in_area == 3  # not 2 with a third place dropped
    done = await h.job(job.id)
    assert done.status is JobStatus.COMPLETED  # no false MAX_RESULTS stop, no cell skipped
    assert await h.count(job.id, CellStatus.SKIPPED) == 0


async def test_drift_recorded_after_hard_stop(sim: SimClock) -> None:
    collector = two_per_cell(sim)
    h = Harness.build(sim, collector=collector)
    collector.script["c3"] = [Delay(10_000, clean())]
    await h.run(spec(max_duration_s=100))
    stages = [s.stage for s in h.health.drift_samples]
    assert stages == [JobStage.COLLECTING]
    assert h.health.drift_samples[0].places == 6


async def test_drift_recorded_after_stage_exception(sim: SimClock) -> None:
    repos = in_memory_repositories(sim, MemoryStore())
    h = Harness.build(sim, collector=two_per_cell(sim), repos=repos, jobs=FailingFinish(repos.jobs))
    job = await h.run()
    assert job.status is JobStatus.FAILED
    assert [s.stage for s in h.health.drift_samples] == [JobStage.COLLECTING]


async def test_drift_write_failure_after_a_clean_stage_fails_the_job(sim: SimClock) -> None:
    """After a stage that ended well the drift write is part of the stage: not swallowed."""
    h = Harness.build(sim, collector=two_per_cell(sim))
    with_failing_drift(h)
    job = await h.run()
    assert job.status is JobStatus.FAILED
    assert job.error is not None and job.error.startswith("StorageError")


async def test_drift_write_failure_during_hard_stop_keeps_the_result(sim: SimClock) -> None:
    """While a hard stop unwinds the stage, a failed drift write must not mask the stop."""
    h = Harness.build(sim, collector=two_per_cell(sim))
    with_failing_drift(h)
    h.collector.script["c3"] = [Delay(10_000, clean())]
    job = await h.run(spec(max_duration_s=100))
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.MAX_DURATION
    assert len(h.store.scores) == 6  # scoring still ran
