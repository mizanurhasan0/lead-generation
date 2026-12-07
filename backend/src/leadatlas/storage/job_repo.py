"""``PgJobRepo``: job lifecycle with compare-and-set transitions (05-storage.md 6.1).

Cells, results and counts come from ``PgCellOps`` (``cell_repo.py``).
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, insert, literal_column, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.enums import CellStatus, JobStage, JobStatus, StopReason
from leadatlas.domain.errors import Conflict, NotFound
from leadatlas.domain.ids import JobId, UserId
from leadatlas.domain.models import GeoArea, Job, JobSpec, Page, PageRequest, Progress
from leadatlas.domain.ports import Clock
from leadatlas.storage import cursor
from leadatlas.storage.cell_repo import PgCellOps, job_exists
from leadatlas.storage.db import Database
from leadatlas.storage.job_rules import (
    FINAL_STATUSES,
    RESET_ON_RESUME,
    RESUMABLE_STATUSES,
    UNFINISHED_STATUSES,
    check_transition,
)
from leadatlas.storage.mappers.job import (
    SPEC_VERSION,
    area_to_json,
    initial_progress,
    progress_to_json,
    row_to_job,
    spec_to_json,
)
from leadatlas.storage.paging import keyset_page
from leadatlas.storage.tables import JobCellRow, JobRow

JOB_SCOPE = cursor.CursorScope("job", "created_at", descending=True)
_QUEUED_STAGE_JSON = "jsonb_build_object('stage', 'queued')"  # constant SQL, no user input


def _values(statuses: frozenset[JobStatus]) -> list[str]:
    return sorted(str(s) for s in statuses)


class PgJobRepo(PgCellOps):
    """``JobRepo`` on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock, signing_key: bytes, *, count_cap: int):
        super().__init__(db, clock)
        self._key = signing_key
        self._cap = count_cap

    async def create(self, spec: JobSpec, created_by: UserId | None) -> Job:
        """Insert a ``PENDING`` job with zero progress in stage ``QUEUED``."""
        now = self._clock.now()
        values = {
            "name": spec.name,
            "status": str(JobStatus.PENDING),
            "stage": str(JobStage.QUEUED),
            "spec": spec_to_json(spec),
            "spec_version": SPEC_VERSION,
            "progress": progress_to_json(initial_progress(now)),
            "progress_updated_at": now,
            "created_by": created_by,
            "created_at": now,
        }

        async def tx(conn: AsyncConnection) -> Job:
            stmt = insert(JobRow).values(**values).returning(*JobRow.__table__.c)
            return row_to_job((await conn.execute(stmt)).mappings().one())

        return await self._db.run(tx)

    async def get(self, job_id: JobId) -> Job | None:
        """The job, or ``None``."""

        async def read(conn: AsyncConnection) -> Job | None:
            stmt = select(JobRow.__table__).where(JobRow.id == job_id)
            row = (await conn.execute(stmt)).mappings().first()
            return None if row is None else row_to_job(row)

        return await self._db.run(read)

    async def list(self, page: PageRequest) -> Page[Job]:
        """Jobs newest first (``created_at DESC, id DESC``) with keyset cursors."""
        return await keyset_page(
            self._db,
            self._key,
            JOB_SCOPE,
            page,
            table=JobRow,
            mapper=row_to_job,
            count_cap=self._cap,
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
        """One compare-and-set on the status; ``False`` when another actor won."""
        reason, stored_error = check_transition(expected, to, stop_reason, error)
        now = self._clock.now()
        values: dict[str, Any] = {
            "status": str(to),
            "stop_reason": None if reason is None else str(reason),
            "error": stored_error,
        }
        if to is JobStatus.RUNNING:
            values["started_at"] = func.coalesce(JobRow.started_at, now)
        if to in FINAL_STATUSES:
            values["finished_at"] = now
        stmt = (
            update(JobRow)
            .where(JobRow.id == job_id, JobRow.status.in_(_values(expected)))
            .values(**values)
        )
        return await self._cas(job_id, stmt)

    async def prepare_resume(self, job_id: JobId) -> bool:
        """Return a partial, failed or cancelled job to ``PENDING`` and reset its cells."""
        stmt = (
            update(JobRow)
            .where(JobRow.id == job_id, JobRow.status.in_(_values(RESUMABLE_STATUSES)))
            .values(
                status=str(JobStatus.PENDING),
                stop_reason=None,
                error=None,
                finished_at=None,
                cancel_requested=False,
                stage=str(JobStage.QUEUED),
                progress=JobRow.progress.op("||")(literal_column(_QUEUED_STAGE_JSON)),
            )
        )
        reset = (
            update(JobCellRow)
            .where(
                JobCellRow.job_id == job_id,
                JobCellRow.status.in_(sorted(str(s) for s in RESET_ON_RESUME)),
            )
            .values(status=str(CellStatus.PENDING), claimed_at=None)
        )
        return await self._cas(job_id, stmt, reset)

    async def _cas(self, job_id: JobId, stmt: Any, *after: Any) -> bool:
        async def tx(conn: AsyncConnection) -> bool:
            if (await conn.execute(stmt)).rowcount == 0:
                if not await job_exists(conn, job_id):
                    raise NotFound(f"no job {job_id}")
                return False
            for follow_up in after:
                await conn.execute(follow_up)
            return True

        return await self._db.run(tx)

    async def set_area(self, job_id: JobId, area: GeoArea) -> None:
        """Store the area once; a different second area raises ``Conflict``."""
        data = area_to_json(area)
        stmt = (
            update(JobRow)
            .where(JobRow.id == job_id, JobRow.area.is_(None) | (JobRow.area == data))
            .values(area=data)
        )
        await self._guarded(job_id, stmt, f"job {job_id} already has a different area")

    async def update_progress(self, job_id: JobId, progress: Progress) -> None:
        """Replace the progress unless a newer write already landed (monotonic guard)."""
        stmt = (
            update(JobRow)
            .where(JobRow.id == job_id, JobRow.progress_updated_at <= progress.updated_at)
            .values(
                progress=progress_to_json(progress),
                stage=str(progress.stage),
                progress_updated_at=progress.updated_at,
            )
        )

        async def tx(conn: AsyncConnection) -> None:
            if (await conn.execute(stmt)).rowcount == 0 and not await job_exists(conn, job_id):
                raise NotFound(f"no job {job_id}")

        await self._db.run(tx)

    async def request_cancel(self, job_id: JobId) -> None:
        """Set the cancel flag of a pending or running job; ``Conflict`` once finished."""
        stmt = (
            update(JobRow)
            .where(JobRow.id == job_id, JobRow.status.in_(_values(UNFINISHED_STATUSES)))
            .values(cancel_requested=True)
        )
        await self._guarded(job_id, stmt, f"job {job_id} is already finished")

    async def _guarded(self, job_id: JobId, stmt: Any, conflict: str) -> None:
        async def tx(conn: AsyncConnection) -> None:
            if (await conn.execute(stmt)).rowcount == 0:
                if not await job_exists(conn, job_id):
                    raise NotFound(f"no job {job_id}")
                raise Conflict(conflict)

        await self._db.run(tx)

    async def is_cancel_requested(self, job_id: JobId) -> bool:
        """The cancel flag; ``NotFound`` for an unknown job."""

        async def read(conn: AsyncConnection) -> bool:
            stmt = select(JobRow.cancel_requested).where(JobRow.id == job_id)
            value = (await conn.execute(stmt)).scalar_one_or_none()
            if value is None:
                raise NotFound(f"no job {job_id}")
            return bool(value)

        return await self._db.run(read)

    async def list_unfinished(self) -> Sequence[Job]:
        """``PENDING`` and ``RUNNING`` jobs, oldest first."""

        async def read(conn: AsyncConnection) -> list[Job]:
            stmt = (
                select(JobRow.__table__)
                .where(JobRow.status.in_(_values(UNFINISHED_STATUSES)))
                .order_by(JobRow.created_at, JobRow.id)
            )
            return [row_to_job(r) for r in (await conn.execute(stmt)).mappings()]

        return await self._db.run(read)
