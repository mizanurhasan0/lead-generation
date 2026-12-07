"""``PgJobRepo`` control flow and SQL shape on a scripted connection (no server)."""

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
    JobStatus,
    NotFound,
    PageRequest,
    StopReason,
)
from leadatlas.storage.job_repo import PgJobRepo
from leadatlas.storage.mappers.job import progress_to_json, spec_to_json
from tests.fakes import FakeClock
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_area, make_cell, make_job_spec, make_progress
from tests.unit.storage.scripted import Result, ScriptedConn, ScriptedDatabase, when

KEY = b"k" * 32
JOB = JobId(uuid.UUID(int=9))


def job_row(**overrides: object) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": JOB,
        "name": "x",
        "status": "pending",
        "stage": "queued",
        "stop_reason": None,
        "error": None,
        "cancel_requested": False,
        "spec": spec_to_json(make_job_spec()),
        "spec_version": 1,
        "progress": progress_to_json(make_progress()),
        "progress_updated_at": DEFAULT_START,
        "area": None,
        "next_ordinal": 0,
        "created_by": None,
        "created_at": DEFAULT_START,
        "started_at": None,
        "finished_at": None,
    }
    row.update(overrides)
    return row


def cell_row(cell_id: str = "c0") -> dict[str, Any]:
    cell = make_cell(cell_id)
    return {
        "keyword": "dentist",
        "cell_id": cell_id,
        "parent_cell_id": None,
        "depth": 0,
        "zoom": 14,
        "min_lat": cell.bbox.min_lat,
        "min_lng": cell.bbox.min_lng,
        "max_lat": cell.bbox.max_lat,
        "max_lng": cell.bbox.max_lng,
        "center_lat": cell.center.lat,
        "center_lng": cell.center.lng,
        "status": "running",
        "attempts": 1,
        "found": 0,
        "new_count": 0,
        "truncated_reason": None,
        "claimed_at": DEFAULT_START,
        "finished_at": None,
    }


def repo(conn: ScriptedConn) -> tuple[PgJobRepo, ScriptedDatabase]:
    db = ScriptedDatabase(conn)
    return PgJobRepo(db, FakeClock(), KEY, count_cap=100), db


async def test_create_get_list() -> None:
    conn = ScriptedConn(
        when(("INSERT INTO job", Result([job_row()])), ("FROM job", Result([job_row()])))
    )
    jobs, _ = repo(conn)
    created = await jobs.create(make_job_spec(), None)
    assert created.id == JOB
    assert await jobs.get(JOB) == created
    page = await jobs.list(PageRequest(limit=1, with_total=True))
    assert page.items == (created,)
    assert "ORDER BY job.created_at DESC, job.id DESC" in conn.executed[-2]


async def test_list_cursor() -> None:
    rows = [job_row(id=uuid.UUID(int=i)) for i in (3, 2)]
    conn = ScriptedConn(when(("FROM job", Result(rows))))
    jobs, _ = repo(conn)
    first = await jobs.list(PageRequest(limit=1))
    assert first.next_cursor is not None
    await jobs.list(PageRequest(limit=1, cursor=first.next_cursor))
    assert "(job.created_at, job.id) < (" in conn.executed[-1]


async def test_transition_paths() -> None:
    conn = ScriptedConn(when(("UPDATE job", Result(rowcount=1))))
    jobs, _ = repo(conn)
    assert await jobs.transition(JOB, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING)
    assert "coalesce(job.started_at" in conn.executed[-1]
    lost = ScriptedConn(
        when(("UPDATE job", Result(rowcount=0)), ("SELECT job.id", Result([{"id": JOB}])))
    )
    jobs, _ = repo(lost)
    assert not await jobs.transition(
        JOB,
        expected=frozenset({JobStatus.RUNNING}),
        to=JobStatus.PARTIAL,
        stop_reason=StopReason.BLOCKED,
    )
    missing = ScriptedConn(when(("UPDATE job", Result(rowcount=0))))
    jobs, _ = repo(missing)
    with pytest.raises(NotFound):
        await jobs.transition(JOB, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING)


async def test_resume_area_progress_cancel() -> None:
    ok = ScriptedConn(when(("SELECT job.cancel_requested", Result([{"c": True}]))))
    jobs, _ = repo(ok)
    assert await jobs.prepare_resume(JOB)
    assert any("UPDATE job_cell" in s for s in ok.executed)
    await jobs.set_area(JOB, make_area())
    await jobs.update_progress(JOB, make_progress())
    await jobs.request_cancel(JOB)
    assert await jobs.is_cancel_requested(JOB)
    assert await jobs.list_unfinished() == []
    zero = ScriptedConn(
        when(("UPDATE", Result(rowcount=0)), ("SELECT job.id", Result([{"id": JOB}])))
    )
    jobs, _ = repo(zero)
    with pytest.raises(Conflict):
        await jobs.set_area(JOB, make_area())
    with pytest.raises(Conflict):
        await jobs.request_cancel(JOB)
    await jobs.update_progress(JOB, make_progress())  # an older write is dropped silently
    gone = ScriptedConn(when(("UPDATE", Result(rowcount=0))))
    jobs, _ = repo(gone)
    with pytest.raises(NotFound):
        await jobs.request_cancel(JOB)
    with pytest.raises(NotFound):
        await jobs.update_progress(JOB, make_progress())
    with pytest.raises(NotFound):
        await jobs.is_cancel_requested(JOB)


async def test_cells() -> None:
    conn = ScriptedConn(
        when(
            ("WITH alloc", Result([{"jobs": 1, "added": 2}])),
            ("UPDATE job_cell SET status = 'running'", Result([cell_row()])),
            ("FROM job_cell", Result([cell_row()])),
        )
    )
    jobs, db = repo(conn)
    await jobs.add_cells(JOB, "dentist", [make_cell("a"), make_cell("b")])
    assert conn.params[-1]["cell_ids"] == ["a", "b"]
    claimed = await jobs.claim_next_cell(JOB)
    assert claimed is not None
    assert claimed[1].id == "c0"
    assert "FOR UPDATE SKIP LOCKED" in conn.executed[-1]
    assert db.calls[-1]["idempotent"] is False
    await jobs.finish_cell(JOB, "dentist", CellId("c0"), CellStatus.DONE, found=1, new=1)
    (record,) = await jobs.list_cells(JOB)
    assert record.status is CellStatus.RUNNING
    assert await jobs.reset_running_cells(JOB) == 1
    none = ScriptedConn(when(("WITH alloc", Result([{"jobs": 0, "added": 0}]))))
    jobs, _ = repo(none)
    with pytest.raises(NotFound):
        await jobs.add_cells(JOB, "dentist", [make_cell("a")])
    with pytest.raises(NotFound):
        await jobs.add_cells(JOB, "dentist", [])
    assert await jobs.claim_next_cell(JOB) is None


async def test_finish_cell_conflicts() -> None:
    conn = ScriptedConn(
        when(
            ("UPDATE job_cell", Result(rowcount=0)),
            ("SELECT job_cell.status", Result([{"s": "done"}])),
        )
    )
    jobs, _ = repo(conn)
    await jobs.finish_cell(JOB, "k", CellId("c"), CellStatus.DONE, found=0, new=0)
    with pytest.raises(Conflict):
        await jobs.finish_cell(JOB, "k", CellId("c"), CellStatus.BLOCKED, found=0, new=0)
    with pytest.raises(InvalidInput):
        await jobs.finish_cell(JOB, "k", CellId("c"), CellStatus.RUNNING, found=0, new=0)
    missing = ScriptedConn(when(("UPDATE job_cell", Result(rowcount=0))))
    jobs, _ = repo(missing)
    with pytest.raises(NotFound):
        await jobs.finish_cell(JOB, "k", CellId("c"), CellStatus.DONE, found=0, new=0)


async def test_counts_results_candidates() -> None:
    counts_rows = [
        {"status": "done", "keyword": "a", "n": 3, "truncated": 1},
        {"status": "split", "keyword": "a", "n": 1, "truncated": 0},
    ]
    conn = ScriptedConn(
        when(
            ("FROM job LEFT OUTER JOIN job_result", Result([{"total": 4, "in_area": 3, "new": 2}])),
            ("FROM job_cell", Result(counts_rows)),
            ("INSERT INTO job_result", Result([{"inserted": True}])),
        )
    )
    jobs, db = repo(conn)
    counts = await jobs.get_counts(JOB)
    assert counts.cells == {CellStatus.DONE: 3, CellStatus.SPLIT: 1}
    assert (counts.cells_by_keyword["a"], counts.cells_truncated, counts.results_new) == (4, 1, 2)
    assert await jobs.link_result(JOB, BusinessId(uuid.uuid4()), distance_m=None, in_area=True)
    assert db.calls[-1]["retry_unique"] is True
    assert "COALESCE(EXCLUDED.distance_m" in conn.executed[-1]
    required = frozenset({"phone_raw", "hours"})
    assert await jobs.list_detail_candidates(JOB, required=required, recheck_after_s=10) == []
    assert "NULLS LAST" in conn.executed[-1]
    assert await jobs.list_detail_candidates(JOB, required=frozenset(), recheck_after_s=10) == ()
    with pytest.raises(NotFound):
        await repo(ScriptedConn())[0].get_counts(JOB)
