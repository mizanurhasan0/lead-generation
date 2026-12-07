"""Full pipeline over in-memory repositories: clean runs, empty cells, splits (06 C2)."""

from leadatlas.domain import (
    CellStatus,
    JobSignalType,
    JobStage,
    JobStatus,
    TruncationReason,
)
from tests.fakes.repos import MemoryStore
from tests.integration.pipeline.fakes import ScriptCollector, clean, places_for
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import SimClock


def three_per_cell(clock: SimClock) -> ScriptCollector:
    return ScriptCollector(clock, default=lambda q: clean(*places_for(q.cell, 3)))


def row_counts(store: MemoryStore) -> tuple[int, ...]:
    return (
        len(store.businesses),
        len(store.results),
        sum(len(c) for c in store.cells.values()),
        len(store.websites),
        len(store.scores),
    )


async def test_happy_path_completed(sim: SimClock) -> None:
    h = Harness.build(sim, collector=three_per_cell(sim))
    job = await h.run()
    assert job.status is JobStatus.COMPLETED
    assert job.stop_reason is None
    assert job.error is None
    assert job.progress.stage is JobStage.DONE
    assert job.progress.cells_total == 9
    assert job.progress.cells_done == 9
    assert job.progress.places_found == 27
    assert job.progress.places_new == 27
    assert await h.count(job.id, CellStatus.DONE) == 9
    assert (await h.deps.jobs.get_counts(job.id)).results_total == 27
    assert len(h.store.scores) == 27
    assert h.signals.published[-1].data["status"] == "completed"


async def test_empty_cells_are_done(sim: SimClock) -> None:
    h = Harness.build(sim)
    job = await h.run()
    assert job.status is JobStatus.COMPLETED
    assert await h.count(job.id, CellStatus.DONE) == 9
    assert job.progress.places_found == 0


async def test_saturated_cell_5_splits(sim: SimClock) -> None:
    collector = three_per_cell(sim)
    h = Harness.build(sim, collector=collector)
    cell5 = (await h.initial_cells())[5]
    collector.script["c5"] = [clean(*places_for(cell5, 100), saturated=True)]
    job = await h.run()
    statuses = await h.statuses(job.id)
    assert statuses["c5"] is CellStatus.SPLIT
    assert [statuses[f"c5.{i}"] for i in range(4)] == [CellStatus.DONE] * 4
    assert {c.cell_id for c in collector.calls} >= {f"c5.{i}" for i in range(4)}
    assert job.progress.cells_total == 13
    assert job.progress.cells_done == 13
    assert job.status is JobStatus.COMPLETED


async def test_split_respects_max_depth_and_max_cells(sim: SimClock) -> None:
    collector = ScriptCollector(
        sim, default=lambda q: clean(*places_for(q.cell, 1), saturated=True)
    )
    h = Harness.build(sim, collector=collector)
    job = await h.run(spec(grid={"max_depth": 1, "max_cells": 13}))
    records = await h.deps.jobs.list_cells(job.id)
    truncated = {str(r.cell.id): r.truncated_reason for r in records if r.truncated_reason}
    assert len([r for r in records if r.status is CellStatus.SPLIT]) == 1  # 9 + 4 = max_cells
    assert len(records) == 13
    assert all(r.status in {CellStatus.DONE, CellStatus.SPLIT} for r in records)
    children = [str(r.cell.id) for r in records if r.cell.depth == 1]
    assert {truncated[c] for c in children} == {TruncationReason.MAX_DEPTH}
    assert TruncationReason.MAX_CELLS in truncated.values()
    assert job.status is JobStatus.COMPLETED
    assert job.progress.cells_truncated == 12
    cell_events = [s for s in h.signals.published if s.type is JobSignalType.CELL]
    assert sum(1 for e in cell_events if e.data["saturated_unsplit"]) == 12


async def test_unsplittable_cell_is_truncated_min_cell_size(sim: SimClock) -> None:
    collector = three_per_cell(sim)
    h = Harness.build(sim, collector=collector)
    h.planner.unsplittable.add("c0")
    cell0 = (await h.initial_cells())[0]
    collector.script["c0"] = [clean(*places_for(cell0, 5), saturated=True)]
    job = await h.run()
    records = {str(r.cell.id): r for r in await h.deps.jobs.list_cells(job.id)}
    assert records["c0"].truncated_reason is TruncationReason.MIN_CELL_SIZE
    assert records["c0"].status is CellStatus.DONE
    assert job.status is JobStatus.COMPLETED


async def test_rerun_every_stage_idempotent(sim: SimClock) -> None:
    collector = three_per_cell(sim)
    h = Harness.build(sim, collector=collector)
    cell5 = (await h.initial_cells())[5]
    collector.script["c5"] = [clean(*places_for(cell5, 30), saturated=True)]
    job = await h.run(spec(enrich_mode="key_pages", collect_mode="hybrid"))
    before = row_counts(h.store)
    await h.runner.run(job.id)  # a finished job: duplicate delivery is a no-op
    assert row_counts(h.store) == before
    # Replay every stage as if the run had never finished: same rows afterwards.
    state = h.store.jobs[job.id]
    state.status, state.stop_reason, state.finished_at = JobStatus.RUNNING, None, None
    for cell in h.store.cells[job.id]:
        cell.status = CellStatus.PENDING
    await h.runner.run(job.id)
    assert row_counts(h.store) == before
    assert (await h.job(job.id)).status is JobStatus.COMPLETED
