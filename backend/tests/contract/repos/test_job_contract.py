"""JobRepo contract: transitions, resume, progress, cancel, cells, results (05 §6, 01 §4.6)."""

import uuid
from typing import Any

import pytest

from leadatlas.domain import (
    BusinessId,
    CellId,
    CellStatus,
    Conflict,
    InvalidInput,
    JobId,
    JobStage,
    JobStatus,
    NotFound,
    PageRequest,
    StopReason,
    TruncationReason,
)
from tests.contract.repos.builders import later, place, upsert
from tests.contract.repos.conftest import Harness
from tests.fakes.factories import make_area, make_cell, make_job_spec, make_progress

S = JobStatus
LEGAL = {
    (S.PENDING, S.RUNNING),
    (S.PENDING, S.CANCELLED),
    (S.PENDING, S.FAILED),
    (S.RUNNING, S.COMPLETED),
    (S.RUNNING, S.PARTIAL),
    (S.RUNNING, S.FAILED),
    (S.RUNNING, S.CANCELLED),
}
ARGS: dict[JobStatus, dict[str, Any]] = {
    S.PARTIAL: {"stop_reason": StopReason.BLOCKED},
    S.FAILED: {"error": "boom"},
}


async def _job(h: Harness) -> JobId:
    return (await h.repos.jobs.create(make_job_spec(), None)).id


async def _to(h: Harness, job_id: JobId, status: JobStatus) -> None:
    if status is S.PENDING:
        return
    if status is not S.RUNNING:
        await _to(h, job_id, S.RUNNING)
    current = S.PENDING if status is S.RUNNING else S.RUNNING
    assert await h.repos.jobs.transition(
        job_id, expected=frozenset({current}), to=status, **ARGS.get(status, {})
    )


@pytest.mark.parametrize("src", list(JobStatus))
@pytest.mark.parametrize("dst", list(JobStatus))
async def test_job_status_transitions(harness: Harness, src: JobStatus, dst: JobStatus) -> None:
    job_id = await _job(harness)
    await _to(harness, job_id, src)
    call = harness.repos.jobs.transition(
        job_id, expected=frozenset({src}), to=dst, **ARGS.get(dst, {})
    )
    if (src, dst) not in LEGAL:
        with pytest.raises(InvalidInput):
            await call
        return
    assert await call
    job = await harness.repos.jobs.get(job_id)
    assert job is not None
    assert job.status is dst
    assert (job.started_at is not None) == (S.RUNNING in (src, dst))
    assert (job.finished_at is not None) == (dst is not S.RUNNING)


async def test_transition_guards(harness: Harness) -> None:
    job_id = await _job(harness)
    jobs = harness.repos.jobs
    assert not await jobs.transition(job_id, expected=frozenset({S.RUNNING}), to=S.COMPLETED)
    with pytest.raises(InvalidInput):
        await jobs.transition(job_id, expected=frozenset({S.PENDING}), to=S.FAILED)
    with pytest.raises(InvalidInput):
        await jobs.transition(job_id, expected=frozenset({S.RUNNING}), to=S.PARTIAL)
    with pytest.raises(NotFound):
        await jobs.transition(JobId(uuid.uuid4()), expected=frozenset({S.PENDING}), to=S.RUNNING)
    assert await jobs.transition(job_id, expected=frozenset({S.PENDING}), to=S.CANCELLED)
    job = await jobs.get(job_id)
    assert job is not None
    assert job.stop_reason is StopReason.CANCELLED


async def test_prepare_resume(harness: Harness) -> None:
    jobs = harness.repos.jobs
    job_id = await _job(harness)
    assert not await jobs.prepare_resume(job_id)
    await jobs.add_cells(job_id, "dentist", [make_cell("a"), make_cell("b"), make_cell("c")])
    for _ in range(3):
        await jobs.claim_next_cell(job_id)
    await jobs.finish_cell(job_id, "dentist", CellId("a"), CellStatus.BLOCKED, found=0, new=0)
    await jobs.finish_cell(job_id, "dentist", CellId("b"), CellStatus.DONE, found=3, new=1)
    await _to(harness, job_id, S.PARTIAL)
    assert await jobs.prepare_resume(job_id)
    job = await jobs.get(job_id)
    assert job is not None
    assert (job.status, job.stop_reason, job.finished_at) == (S.PENDING, None, None)
    assert job.progress.stage is JobStage.QUEUED
    statuses = {r.cell.id: r.status for r in await jobs.list_cells(job_id)}
    assert statuses == {"a": CellStatus.PENDING, "b": CellStatus.DONE, "c": CellStatus.PENDING}
    with pytest.raises(NotFound):
        await jobs.prepare_resume(JobId(uuid.uuid4()))


async def test_area_progress_cancel(harness: Harness) -> None:
    jobs = harness.repos.jobs
    job_id = await _job(harness)
    await jobs.set_area(job_id, make_area())
    await jobs.set_area(job_id, make_area())
    with pytest.raises(Conflict):
        await jobs.set_area(job_id, make_area(name="Elsewhere"))
    await jobs.update_progress(job_id, make_progress(later(10), places_found=5))
    await jobs.update_progress(job_id, make_progress(later(5), places_found=1))
    job = await jobs.get(job_id)
    assert job is not None
    assert job.progress.places_found == 5
    assert job.area == make_area()
    assert not await jobs.is_cancel_requested(job_id)
    await jobs.request_cancel(job_id)
    await jobs.update_progress(job_id, make_progress(later(20)))
    assert await jobs.is_cancel_requested(job_id)
    await _to(harness, job_id, S.FAILED)
    with pytest.raises(Conflict):
        await jobs.request_cancel(job_id)
    assert await jobs.prepare_resume(job_id)
    assert not await jobs.is_cancel_requested(job_id)
    with pytest.raises(NotFound):
        await jobs.is_cancel_requested(JobId(uuid.uuid4()))


async def test_add_cells_idempotent_and_claim_order(harness: Harness) -> None:
    jobs = harness.repos.jobs
    job_id = await _job(harness)
    await jobs.add_cells(job_id, "dentist", [make_cell("c1"), make_cell("c2")])
    await jobs.add_cells(job_id, "dentist", [make_cell("c1"), make_cell("c2")])
    await jobs.add_cells(job_id, "clinic", [make_cell("c1")])
    claimed = await jobs.claim_next_cell(job_id)
    assert claimed is not None
    assert (claimed[0], claimed[1].id) == ("dentist", "c1")
    child = make_cell("c1.0", depth=1, parent_id=CellId("c1"))
    await jobs.add_cells(job_id, "dentist", [child])
    await jobs.finish_cell(job_id, "dentist", CellId("c1"), CellStatus.SPLIT, found=120, new=100)
    order = []
    while (nxt := await jobs.claim_next_cell(job_id)) is not None:
        order.append((nxt[0], nxt[1].id))
    assert order == [("dentist", "c2"), ("clinic", "c1"), ("dentist", "c1.0")]
    records = await jobs.list_cells(job_id)
    assert len(records) == 4
    assert all(r.attempts == 1 for r in records)
    with pytest.raises(NotFound):
        await jobs.add_cells(JobId(uuid.uuid4()), "x", [make_cell("z")])


async def test_finish_cell_guards(harness: Harness) -> None:
    jobs = harness.repos.jobs
    job_id = await _job(harness)
    await jobs.add_cells(job_id, "dentist", [make_cell("a")])
    with pytest.raises(Conflict):
        await jobs.finish_cell(job_id, "dentist", CellId("a"), CellStatus.DONE, found=0, new=0)
    with pytest.raises(InvalidInput):
        await jobs.finish_cell(job_id, "dentist", CellId("a"), CellStatus.RUNNING, found=0, new=0)
    with pytest.raises(InvalidInput):
        await jobs.finish_cell(
            job_id, "dentist", CellId("a"), CellStatus.SPLIT, found=0, new=0,
            truncated_reason=TruncationReason.MAX_DEPTH,
        )  # fmt: skip
    await jobs.claim_next_cell(job_id)
    await jobs.finish_cell(job_id, "dentist", CellId("a"), CellStatus.PENDING, found=0, new=0)
    await jobs.claim_next_cell(job_id)
    await jobs.finish_cell(
        job_id, "dentist", CellId("a"), CellStatus.DONE, found=150, new=150,
        truncated_reason=TruncationReason.MAX_DEPTH,
    )  # fmt: skip
    await jobs.finish_cell(job_id, "dentist", CellId("a"), CellStatus.DONE, found=1, new=1)
    with pytest.raises(NotFound):
        await jobs.finish_cell(job_id, "dentist", CellId("zz"), CellStatus.DONE, found=0, new=0)
    (record,) = await jobs.list_cells(job_id)
    assert (record.status, record.found, record.attempts) == (CellStatus.DONE, 150, 2)
    counts = await jobs.get_counts(job_id)
    assert counts.cells_truncated == 1
    assert counts.cell_count(CellStatus.DONE) == 1


async def test_reset_running_and_unfinished(harness: Harness) -> None:
    jobs = harness.repos.jobs
    job_id = await _job(harness)
    await jobs.add_cells(job_id, "dentist", [make_cell("a"), make_cell("b")])
    await jobs.claim_next_cell(job_id)
    await jobs.claim_next_cell(job_id)
    assert await jobs.reset_running_cells(job_id) == 2
    assert await jobs.reset_running_cells(job_id) == 0
    harness.clock.advance(1)
    other = await _job(harness)
    await _to(harness, other, S.COMPLETED)
    assert [j.id for j in await jobs.list_unfinished()] == [job_id]


async def test_link_result_counts_and_candidates(harness: Harness) -> None:
    jobs = harness.repos.jobs
    job_id = await _job(harness)
    await _to(harness, job_id, S.RUNNING)
    near = await upsert(harness, place("NEAR", at=later(5)))
    far = await upsert(harness, place("FAR", at=later(5), phone_raw="1", website_url="u", hours={}))
    unknown = await upsert(harness, place("UNK", at=later(-5)))
    assert await jobs.link_result(job_id, near.business_id, distance_m=10.0, in_area=True)
    assert not await jobs.link_result(job_id, near.business_id, distance_m=None, in_area=True)
    assert await jobs.link_result(job_id, far.business_id, distance_m=900.0, in_area=True)
    assert await jobs.link_result(job_id, unknown.business_id, distance_m=None, in_area=True)
    with pytest.raises(NotFound):
        await jobs.link_result(job_id, BusinessId(uuid.uuid4()), distance_m=1.0, in_area=True)
    counts = await jobs.get_counts(job_id)
    assert (counts.results_total, counts.results_in_area, counts.results_new) == (3, 3, 2)
    required = frozenset({"phone_raw", "website_url", "hours"})
    candidates = await jobs.list_detail_candidates(job_id, required=required, recheck_after_s=60)
    assert [b for b, _ in candidates] == [near.business_id, unknown.business_id]
    await harness.repos.businesses.mark_detail_checked(near.business_id, harness.clock.now())
    again = await jobs.list_detail_candidates(job_id, required=required, recheck_after_s=60)
    assert [b for b, _ in again] == [unknown.business_id]
    with pytest.raises(InvalidInput):
        await jobs.list_detail_candidates(job_id, required=frozenset({"nope"}), recheck_after_s=1)


async def test_job_list_paging(harness: Harness) -> None:
    ids = []
    for _ in range(5):
        ids.append(await _job(harness))
        harness.clock.advance(1)
    jobs = harness.repos.jobs
    first = await jobs.list(PageRequest(limit=2, with_total=True))
    assert first.total == 5
    seen = [j.id for j in first.items]
    cursor = first.next_cursor
    while cursor is not None:
        page = await jobs.list(PageRequest(limit=2, cursor=cursor))
        seen += [j.id for j in page.items]
        cursor = page.next_cursor
    assert seen == list(reversed(ids))
    assert await jobs.get(JobId(uuid.uuid4())) is None
