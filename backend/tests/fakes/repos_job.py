"""``InMemoryJobRepo``: job lifecycle, cells and results with ``storage.job_rules``."""

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from leadatlas.domain import (
    BusinessId,
    Cell,
    CellId,
    CellRecord,
    CellStatus,
    Clock,
    Conflict,
    GeoArea,
    Job,
    JobCounts,
    JobId,
    JobSpec,
    JobStage,
    JobStatus,
    NotFound,
    Page,
    PageRequest,
    Place,
    Progress,
    StopReason,
    TruncationReason,
    UserId,
)
from leadatlas.storage import cursor
from leadatlas.storage.job_repo import JOB_SCOPE
from leadatlas.storage.job_rules import (
    FINAL_STATUSES,
    RESET_ON_RESUME,
    RESUMABLE_STATUSES,
    UNFINISHED_STATUSES,
    check_finish,
    check_transition,
    detail_columns,
)
from leadatlas.storage.lead_read import capped_total
from leadatlas.storage.mappers.business import record_to_place
from leadatlas.storage.mappers.job import initial_progress
from tests.fakes.repos_store import (
    FAKE_CURSOR_KEY,
    CellState,
    JobState,
    MemoryStore,
    ResultState,
)

DEFAULT_COUNT_CAP = 10_000


class InMemoryJobRepo:
    """``JobRepo`` over a ``MemoryStore`` with the SQL repository's guards and orderings."""

    def __init__(
        self,
        clock: Clock,
        store: MemoryStore | None = None,
        *,
        signing_key: bytes = FAKE_CURSOR_KEY,
        count_cap: int = DEFAULT_COUNT_CAP,
    ) -> None:
        self._clock = clock
        self.store = store or MemoryStore()
        self._key = signing_key
        self._cap = count_cap

    def _job(self, job_id: JobId) -> JobState:
        state = self.store.jobs.get(job_id)
        if state is None:
            msg = f"no job {job_id}"
            raise NotFound(msg)
        return state

    async def create(self, spec: JobSpec, created_by: UserId | None) -> Job:
        """A ``PENDING`` job with zero progress."""
        now = self._clock.now()
        state = JobState(
            id=JobId(self.store.new_id()),
            spec=spec,
            progress=initial_progress(now),
            created_at=now,
            created_by=created_by,
        )
        self.store.jobs[state.id] = state
        self.store.cells[state.id] = []
        return state.to_job()

    async def get(self, job_id: JobId) -> Job | None:
        """The job, or ``None``."""
        state = self.store.jobs.get(job_id)
        return None if state is None else state.to_job()

    async def list(self, page: PageRequest) -> Page[Job]:
        """Newest first with the same signed cursors as the SQL repository."""
        jobs = sorted(self.store.jobs.values(), key=lambda j: (j.created_at, j.id), reverse=True)
        if page.cursor is not None:
            pos = cursor.decode(self._key, page.cursor, JOB_SCOPE, "ts")
            after: tuple[Any, Any] = (pos.key, pos.id)
            jobs = [j for j in jobs if (j.created_at, j.id) < after]
        chunk = jobs[: page.limit]
        next_cursor = None
        if len(jobs) > page.limit:
            last = chunk[-1]
            next_cursor = cursor.encode(
                self._key, JOB_SCOPE, cursor.Position(last.created_at, last.id)
            )
        total, lower = None, False
        if page.with_total and page.cursor is None:
            total, lower = capped_total(len(self.store.jobs), self._cap)
        return Page[Job](
            items=tuple(j.to_job() for j in chunk),
            next_cursor=next_cursor,
            total=total,
            total_is_lower_bound=lower,
        )

    async def transition(
        self,
        job_id: JobId,
        *,
        expected: frozenset[JobStatus],
        to: JobStatus,
        stop_reason: StopReason | None = None,
        error: str | None = None,
    ) -> bool:
        """Compare-and-set on the status."""
        reason, stored_error = check_transition(expected, to, stop_reason, error)
        state = self._job(job_id)
        if state.status not in expected:
            return False
        now = self._clock.now()
        state.status, state.stop_reason, state.error = to, reason, stored_error
        if to is JobStatus.RUNNING and state.started_at is None:
            state.started_at = now
        if to in FINAL_STATUSES:
            state.finished_at = now
        return True

    async def prepare_resume(self, job_id: JobId) -> bool:
        """Back to ``PENDING`` with blocked, failed and running cells reset."""
        state = self._job(job_id)
        if state.status not in RESUMABLE_STATUSES:
            return False
        state.status, state.stop_reason, state.error = JobStatus.PENDING, None, None
        state.finished_at, state.cancel_requested = None, False
        state.progress = state.progress.model_copy(update={"stage": JobStage.QUEUED})
        for cell in self.store.cells[job_id]:
            if cell.status in RESET_ON_RESUME:
                cell.status, cell.claimed_at = CellStatus.PENDING, None
        return True

    async def set_area(self, job_id: JobId, area: GeoArea) -> None:
        """Store the area once; a different second one is a ``Conflict``."""
        state = self._job(job_id)
        if state.area is not None and state.area != area:
            msg = f"job {job_id} already has a different area"
            raise Conflict(msg)
        state.area = area

    async def update_progress(self, job_id: JobId, progress: Progress) -> None:
        """Replace the progress unless a newer write already landed."""
        state = self._job(job_id)
        if state.progress.updated_at <= progress.updated_at:
            state.progress = progress

    async def request_cancel(self, job_id: JobId) -> None:
        """Set the cancel flag; ``Conflict`` once finished."""
        state = self._job(job_id)
        if state.status not in UNFINISHED_STATUSES:
            msg = f"job {job_id} is already finished"
            raise Conflict(msg)
        state.cancel_requested = True

    async def is_cancel_requested(self, job_id: JobId) -> bool:
        """The cancel flag."""
        return self._job(job_id).cancel_requested

    async def add_cells(self, job_id: JobId, keyword: str, cells: Sequence[Cell]) -> None:
        """Idempotent, order-preserving insert with ordinals from the job's allocator."""
        state = self._job(job_id)
        rows = self.store.cells[job_id]
        known = {(c.keyword, c.cell.id) for c in rows}
        base = state.next_ordinal
        state.next_ordinal += len(cells)
        for idx, cell in enumerate(cells):
            if (keyword, cell.id) not in known:
                known.add((keyword, cell.id))
                rows.append(CellState(keyword=keyword, cell=cell, ordinal=base + idx))

    async def claim_next_cell(self, job_id: JobId) -> tuple[str, Cell] | None:
        """The next pending cell by depth, then ordinal, marked ``RUNNING``."""
        pending = [c for c in self.store.cells.get(job_id, []) if c.status is CellStatus.PENDING]
        if not pending:
            return None
        cell = min(pending, key=lambda c: (c.cell.depth, c.ordinal))
        cell.status, cell.claimed_at = CellStatus.RUNNING, self._clock.now()
        cell.attempts += 1
        return cell.keyword, cell.cell

    async def finish_cell(  # noqa: PLR0913 - mirrors the port signature
        self,
        job_id: JobId,
        keyword: str,
        cell_id: CellId,
        status: CellStatus,
        *,
        found: int,
        new: int,
        truncated_reason: TruncationReason | None = None,
    ) -> None:
        """Move a ``RUNNING`` cell; same status is a no-op, others ``Conflict``."""
        check_finish(status, truncated_reason)
        rows = self.store.cells.get(job_id, [])
        cell = next((c for c in rows if c.keyword == keyword and c.cell.id == cell_id), None)
        if cell is None:
            msg = f"no cell {cell_id} for {keyword!r} in job {job_id}"
            raise NotFound(msg)
        if cell.status is not CellStatus.RUNNING:
            if cell.status is status:
                return
            msg = f"cell {cell_id} is {cell.status}, not running"
            raise Conflict(msg)
        released = status is CellStatus.PENDING
        cell.status, cell.found, cell.new = status, found, new
        cell.truncated_reason = truncated_reason
        cell.finished_at = None if released else self._clock.now()
        if released:
            cell.claimed_at = None

    async def list_cells(self, job_id: JobId) -> Sequence[CellRecord]:
        """Every cell by depth, then ordinal."""
        rows = sorted(self.store.cells.get(job_id, []), key=lambda c: (c.cell.depth, c.ordinal))
        return tuple(c.to_record() for c in rows)

    async def get_counts(self, job_id: JobId) -> JobCounts:
        """Counters from the stored rows."""
        state = self._job(job_id)
        cells: dict[CellStatus, int] = {}
        by_keyword: dict[str, int] = {}
        for c in self.store.cells[job_id]:
            cells[c.status] = cells.get(c.status, 0) + 1
            by_keyword[c.keyword] = by_keyword.get(c.keyword, 0) + 1
        results = [(b, r) for (j, b), r in self.store.results.items() if j == job_id]
        started = state.started_at
        new = sum(
            1
            for b, _ in results
            if started is not None and self.store.businesses[b].first_seen_at >= started
        )
        return JobCounts(
            cells=cells,
            cells_by_keyword=by_keyword,
            cells_truncated=sum(1 for c in self.store.cells[job_id] if c.truncated_reason),
            results_total=len(results),
            results_in_area=sum(1 for _, r in results if r.in_area),
            results_new=new,
        )

    async def link_result(
        self, job_id: JobId, business_id: BusinessId, *, distance_m: float | None, in_area: bool
    ) -> bool:
        """Link a business; ``True`` when new. A known distance survives a ``None``."""
        self._job(job_id)
        if business_id not in self.store.businesses:
            msg = f"no business {business_id}"
            raise NotFound(msg)
        key = (job_id, business_id)
        old = self.store.results.get(key)
        distance = distance_m if distance_m is not None or old is None else old.distance_m
        linked_at = self._clock.now() if old is None else old.linked_at
        self.store.results[key] = ResultState(distance, in_area, linked_at)
        return old is None

    async def list_detail_candidates(
        self, job_id: JobId, *, required: frozenset[str], recheck_after_s: int
    ) -> Sequence[tuple[BusinessId, Place]]:
        """In-area results missing a required field and not checked recently."""
        columns = detail_columns(required)
        if not columns:
            return ()
        cutoff = self._clock.now() - timedelta(seconds=recheck_after_s)
        found = []
        for (j, bid), result in self.store.results.items():
            rec = self.store.businesses[bid]
            if j != job_id or not result.in_area:
                continue
            if all(getattr(rec, c) is not None for c in columns):
                continue
            if rec.detail_checked_at is not None and rec.detail_checked_at >= cutoff:
                continue
            far = result.distance_m is None
            found.append(((far, result.distance_m or 0.0, bid), rec))
        found.sort(key=lambda item: item[0])
        return tuple((BusinessId(key[2]), record_to_place(rec)) for key, rec in found)

    async def reset_running_cells(self, job_id: JobId) -> int:
        """``RUNNING`` cells back to ``PENDING``; return how many."""
        count = 0
        for cell in self.store.cells.get(job_id, []):
            if cell.status is CellStatus.RUNNING:
                cell.status, cell.claimed_at = CellStatus.PENDING, None
                count += 1
        return count

    async def list_unfinished(self) -> Sequence[Job]:
        """``PENDING`` and ``RUNNING`` jobs, oldest first."""
        jobs = [j for j in self.store.jobs.values() if j.status in UNFINISHED_STATUSES]
        return tuple(j.to_job() for j in sorted(jobs, key=lambda j: (j.created_at, j.id)))
