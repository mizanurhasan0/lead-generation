"""Stop reasons and failure boundaries end to end (06 A4.1, A4.10, A4.11)."""

import asyncio
from typing import Any

from leadatlas.domain import (
    CellQuery,
    CellStatus,
    CollectResult,
    FormatChanged,
    JobStatus,
    LeadFilter,
    StopReason,
)
from tests.fakes.repos import MemoryStore, in_memory_repositories
from tests.integration.pipeline.fakes import Delay, ScriptCollector, clean, places_for
from tests.integration.pipeline.faults import FailingBusinesses, FailingFinish
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import SimClock

SITE = {"website_url": "https://acme.example/"}


def per_cell(clock: SimClock, count: int, **fields: Any) -> ScriptCollector:
    return ScriptCollector(clock, default=lambda q: clean(*places_for(q.cell, count, **fields)))


async def test_max_results_exact(sim: SimClock) -> None:
    h = Harness.build(sim, collector=per_cell(sim, 10, **SITE))
    job = await h.run(spec(max_results=25, enrich_mode="key_pages"))
    counts = await h.deps.jobs.get_counts(job.id)
    assert counts.results_in_area == 25
    statuses = await h.statuses(job.id)
    assert [statuses[f"c{i}"] for i in range(3)] == [CellStatus.DONE] * 3
    assert [statuses[f"c{i}"] for i in range(3, 9)] == [CellStatus.SKIPPED] * 6
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.MAX_RESULTS
    assert [c.max_results for c in h.collector.calls] == [25, 15, 5]
    assert len(h.crawler.calls) == 1  # one domain, enrich ran
    assert len(h.store.scores) == 25


async def test_max_results_reached_exactly_by_last_cell_completes(sim: SimClock) -> None:
    h = Harness.build(sim, collector=per_cell(sim, 3))
    job = await h.run(spec(max_results=27))
    assert job.status is JobStatus.COMPLETED
    assert (await h.deps.jobs.get_counts(job.id)).results_in_area == 27


async def test_max_results_truncation_recollect(sim: SimClock) -> None:
    collector = ScriptCollector(sim)
    h = Harness.build(sim, collector=collector)
    c0, c1 = (await h.initial_cells())[:2]
    first = places_for(c0, 10)
    collector.script["c0"] = [clean(*first)]
    collector.script["c1"] = [
        clean(*first, *places_for(c1, 5)),
        clean(*first, *places_for(c1, 30)),
    ]
    job = await h.run(spec(max_results=25))
    assert [c.max_results for c in collector.calls_for("c1")] == [15, None]
    assert (await h.deps.jobs.get_counts(job.id)).results_in_area == 25
    assert job.stop_reason is StopReason.MAX_RESULTS


async def test_deadline_partial_cancels_slow_cell(sim: SimClock) -> None:
    collector = per_cell(sim, 2, **SITE)
    h = Harness.build(sim, collector=collector)
    collector.script["c3"] = [Delay(10_000, clean())]
    job = await h.run(spec(max_duration_s=100, enrich_mode="key_pages"))
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.MAX_DURATION
    assert collector.cancelled == ["c3"]
    assert (await h.statuses(job.id))["c3"] is CellStatus.PENDING
    assert h.crawler.calls == []  # enrich did not run
    assert len(h.store.scores) == 6  # score ran
    assert h.browsers()[0].close_calls >= 1
    assert sim.elapsed() < 100 + 30 + 10


async def test_deadline_in_flight_cell_finishes_within_grace(sim: SimClock) -> None:
    collector = per_cell(sim, 1)
    h = Harness.build(sim, collector=collector)
    cell = (await h.initial_cells())[3]
    collector.script["c3"] = [Delay(110, clean(*places_for(cell, 4)))]
    job = await h.run(spec(max_duration_s=100))
    statuses = await h.statuses(job.id)
    assert statuses["c3"] is CellStatus.DONE
    assert statuses["c4"] is CellStatus.PENDING
    assert collector.cancelled == []
    assert job.stop_reason is StopReason.MAX_DURATION


async def test_cancel_mid_collect(sim: SimClock) -> None:
    collector = per_cell(sim, 1)
    h = Harness.build(sim, collector=collector)
    collector.script["c2"] = [Delay(500, clean())]
    job = await h.create()

    async def cancel_later() -> float:
        await sim.sleep(50)
        await h.service.cancel(job.id)
        return sim.elapsed()

    asked, _ = await asyncio.gather(cancel_later(), h.runner.run(job.id))
    done = await h.job(job.id)
    assert done.status is JobStatus.CANCELLED
    assert done.stop_reason is StopReason.CANCELLED
    assert collector.cancelled == ["c2"]
    assert (await h.statuses(job.id))["c2"] is CellStatus.PENDING
    assert h.browsers()[0].close_calls >= 1
    assert h.store.scores == {}
    assert done.finished_at is not None
    assert (done.finished_at - h.clock.now()).total_seconds() <= 0
    assert sim.elapsed() - asked < 5


async def test_cancel_pending_job(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()
    cancelled = await h.service.cancel(job.id)
    assert cancelled.status is JobStatus.CANCELLED
    await h.runner.run(job.id)
    assert h.collector.calls == []
    assert (await h.job(job.id)).status is JobStatus.CANCELLED


async def test_cancel_not_overwritten_by_completion(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.create()

    def last_cell(query: CellQuery) -> CollectResult:
        if str(query.cell.id) == "c8":
            h.store.jobs[job.id].cancel_requested = True
        return clean()

    h.collector._default = last_cell  # script the side effect of the last cell
    await h.runner.run(job.id)
    done = await h.job(job.id)
    assert await h.count(job.id, CellStatus.DONE) == 9
    assert done.status is JobStatus.CANCELLED


async def test_format_changed_partial(sim: SimClock) -> None:
    collector = per_cell(sim, 1, **SITE)
    h = Harness.build(sim, collector=collector)
    collector.script["c3"] = [FormatChanged("payload unreadable")]
    job = await h.run(spec(collect_mode="hybrid", enrich_mode="key_pages"))
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.FORMAT_CHANGED
    statuses = await h.statuses(job.id)
    assert statuses["c3"] is CellStatus.PENDING
    assert statuses["c4"] is CellStatus.PENDING
    assert h.detail.calls == []  # detail skipped
    assert len(h.crawler.calls) == 1  # enrich ran
    assert any(s.format_changed for s in h.health.drift_samples)


async def test_drift_tripwire(sim: SimClock) -> None:
    collector = ScriptCollector(sim)
    h = Harness.build(sim, collector=collector)
    cell = (await h.initial_cells())[0]
    hollow = places_for(cell, 45, location=None, primary_category=None)
    collector.script["c0"] = [clean(*hollow)]
    job = await h.run()
    assert job.stop_reason is StopReason.FORMAT_CHANGED
    assert [c.cell_id for c in collector.calls] == ["c0"]
    assert sum(1 for s in h.health.drift_samples if s.format_changed) == 1


async def test_error_budget_consecutive(sim: SimClock) -> None:
    collector = per_cell(sim, 1)
    h = Harness.build(sim, collector=collector)
    for cell_id in ("c0", "c1", "c2"):
        collector.script[cell_id] = [RuntimeError("collector bug")]
    job = await h.run()
    statuses = await h.statuses(job.id)
    assert [statuses[f"c{i}"] for i in range(3)] == [CellStatus.FAILED] * 3
    assert statuses["c3"] is CellStatus.PENDING
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.ERROR_BUDGET


async def test_single_failed_cell_partial(sim: SimClock) -> None:
    collector = per_cell(sim, 1)
    h = Harness.build(sim, collector=collector)
    collector.script["c4"] = [RuntimeError("collector bug")]
    job = await h.run()
    assert await h.count(job.id, CellStatus.DONE) == 8
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.ERROR_BUDGET


async def test_bad_place_does_not_fail_cell(sim: SimClock) -> None:
    store = MemoryStore()
    repos = in_memory_repositories(sim, store)
    businesses = FailingBusinesses(repos.businesses, {"P-c0-1"})
    h = Harness.build(sim, collector=per_cell(sim, 3), repos=repos, businesses=businesses)
    job = await h.run()
    assert (await h.statuses(job.id))["c0"] is CellStatus.DONE
    assert job.status is JobStatus.COMPLETED
    assert job.progress.places_found == 26


async def test_most_places_failing_fails_cell(sim: SimClock) -> None:
    repos = in_memory_repositories(sim, MemoryStore())
    bad = {f"P-c1-{i}" for i in range(3)}
    businesses = FailingBusinesses(repos.businesses, bad)
    h = Harness.build(sim, collector=per_cell(sim, 3), repos=repos, businesses=businesses)
    job = await h.run()
    assert (await h.statuses(job.id))["c1"] is CellStatus.FAILED
    assert job.stop_reason is StopReason.ERROR_BUDGET


async def test_unexpected_exception_failed(sim: SimClock) -> None:
    h = Harness.build(sim)
    h.planner.raise_on_plan = RuntimeError("planner bug")
    job = await h.run()
    assert job.status is JobStatus.FAILED
    assert job.error == "RuntimeError: planner bug"
    assert job.area is not None  # the stored area stays


async def test_storage_failure_fails_job_and_keeps_rows(sim: SimClock) -> None:
    repos = in_memory_repositories(sim, MemoryStore())
    h = Harness.build(sim, collector=per_cell(sim, 2), repos=repos, jobs=FailingFinish(repos.jobs))
    job = await h.run()
    assert job.status is JobStatus.FAILED
    assert job.error is not None
    assert job.error.startswith("StorageError")
    assert len(h.store.results) == 6
    assert await h.count(job.id, CellStatus.RUNNING) == 0


async def test_location_not_found_failed(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.run(spec(location={"kind": "city", "name": "Atlantis"}))
    assert job.status is JobStatus.FAILED
    assert job.error is not None
    assert job.error.startswith("location_not_found")
    resumed = await h.service.resume(job.id)
    assert resumed.status is JobStatus.PENDING


async def test_score_uses_job_profile_and_in_area_only(sim: SimClock) -> None:
    collector = per_cell(sim, 1)
    h = Harness.build(sim, collector=collector)
    job = await h.run(spec(score_profile="custom"))
    leads = [
        lead async for lead in h.deps.businesses.stream(LeadFilter(job_id=job.id, in_area=True))
    ]
    assert {score.profile for score in h.store.scores.values()} == {"custom"}
    assert len(h.store.scores) == len(leads) == 9
