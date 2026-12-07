"""Cells, results and counters of a job (05-storage.md 6.2); mixed into ``PgJobRepo``."""

import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.enums import CellStatus, TruncationReason
from leadatlas.domain.errors import Conflict, NotFound
from leadatlas.domain.ids import BusinessId, CellId, JobId
from leadatlas.domain.models import Cell, CellRecord, JobCounts, Place
from leadatlas.domain.ports import Clock
from leadatlas.storage.db import Database
from leadatlas.storage.job_rules import check_finish, detail_columns
from leadatlas.storage.mappers.business import record_to_place, row_to_record
from leadatlas.storage.mappers.job import cell_columns, row_to_cell, row_to_cell_record
from leadatlas.storage.records import BUSINESS_COLUMNS
from leadatlas.storage.tables import Business, JobCellRow, JobResultRow, JobRow

ADD_CELLS_SQL = text(
    """
WITH alloc AS (
    UPDATE job SET next_ordinal = next_ordinal + CAST(:n AS integer)
    WHERE id = CAST(:job_id AS uuid)
    RETURNING next_ordinal - CAST(:n AS integer) AS base
), ins AS (
    INSERT INTO job_cell (job_id, keyword, cell_id, parent_cell_id, depth, zoom,
                          min_lat, min_lng, max_lat, max_lng, center_lat, center_lng,
                          ordinal, status, attempts, found, new_count, created_at)
    SELECT CAST(:job_id AS uuid), CAST(:keyword AS text), v.cell_id, v.parent_cell_id,
           v.depth, v.zoom,
           v.min_lat, v.min_lng, v.max_lat, v.max_lng, v.center_lat, v.center_lng,
           CAST(alloc.base + v.idx - 1 AS integer), 'pending', 0, 0, 0, CAST(:now AS timestamptz)
    FROM alloc,
         unnest(CAST(:cell_ids AS text[]), CAST(:parents AS text[]), CAST(:depths AS int[]),
                CAST(:zooms AS int[]), CAST(:min_lats AS float8[]), CAST(:min_lngs AS float8[]),
                CAST(:max_lats AS float8[]), CAST(:max_lngs AS float8[]),
                CAST(:center_lats AS float8[]), CAST(:center_lngs AS float8[]))
         WITH ORDINALITY AS v(cell_id, parent_cell_id, depth, zoom, min_lat, min_lng,
                              max_lat, max_lng, center_lat, center_lng, idx)
    ON CONFLICT (job_id, keyword, cell_id) DO NOTHING
    RETURNING 1
)
SELECT (SELECT count(*) FROM alloc) AS jobs, (SELECT count(*) FROM ins) AS added
"""
)

CLAIM_SQL = text(
    """
UPDATE job_cell SET status = 'running', claimed_at = :now, attempts = attempts + 1
WHERE id = (SELECT id FROM job_cell
            WHERE job_id = :job_id AND status = 'pending'
            ORDER BY depth, ordinal LIMIT 1
            FOR UPDATE SKIP LOCKED)
RETURNING *
"""
)


async def job_exists(conn: AsyncConnection, job_id: uuid.UUID) -> bool:
    """Whether a job row with ``job_id`` exists."""
    stmt = select(JobRow.id).where(JobRow.id == job_id)
    return (await conn.execute(stmt)).first() is not None


class PgCellOps:
    """Cell, result and counter methods of ``JobRepo`` on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def add_cells(self, job_id: JobId, keyword: str, cells: Sequence[Cell]) -> None:
        """Persist ``cells`` as ``PENDING`` in order; existing cells are left untouched."""
        params: dict[str, Any] = {
            "job_id": job_id,
            "keyword": keyword,
            "n": len(cells),
            "now": self._clock.now(),
            **cell_columns(cells),
        }

        async def tx(conn: AsyncConnection) -> None:
            if not cells:
                if not await job_exists(conn, job_id):
                    raise NotFound(f"no job {job_id}")
                return
            row = (await conn.execute(ADD_CELLS_SQL, params)).mappings().one()
            if row["jobs"] == 0:
                raise NotFound(f"no job {job_id}")

        await self._db.run(tx)

    async def claim_next_cell(self, job_id: JobId) -> tuple[str, Cell] | None:
        """Mark the next pending cell (depth, then ordinal) ``RUNNING``; never waits on locks."""
        params = {"job_id": job_id, "now": self._clock.now()}

        async def tx(conn: AsyncConnection) -> tuple[str, Cell] | None:
            row = (await conn.execute(CLAIM_SQL, params)).mappings().first()
            return None if row is None else (row["keyword"], row_to_cell(row))

        return await self._db.run(tx, idempotent=False)

    async def finish_cell(  # noqa: PLR0913 - signature fixed by 01-contracts.md section 4.6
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
        """Move a ``RUNNING`` cell to ``status``; ``PENDING`` releases it for a retry."""
        check_finish(status, truncated_reason)
        released = status is CellStatus.PENDING
        now = self._clock.now()
        key = and_(
            JobCellRow.job_id == job_id,
            JobCellRow.keyword == keyword,
            JobCellRow.cell_id == cell_id,
        )
        stmt = (
            update(JobCellRow)
            .where(key, JobCellRow.status == str(CellStatus.RUNNING))
            .values(
                status=str(status),
                found=found,
                new_count=new,
                truncated_reason=None if truncated_reason is None else str(truncated_reason),
                finished_at=None if released else now,
                claimed_at=None if released else JobCellRow.claimed_at,
            )
        )

        async def tx(conn: AsyncConnection) -> None:
            if (await conn.execute(stmt)).rowcount == 1:
                return
            current = (await conn.execute(select(JobCellRow.status).where(key))).scalar()
            if current is None:
                raise NotFound(f"no cell {cell_id} for {keyword!r} in job {job_id}")
            if current != str(status):
                raise Conflict(f"cell {cell_id} is {current}, not running")

        await self._db.run(tx)

    async def list_cells(self, job_id: JobId) -> Sequence[CellRecord]:
        """Every cell of the job by depth, then planner order."""

        async def read(conn: AsyncConnection) -> list[CellRecord]:
            stmt = (
                select(JobCellRow.__table__)
                .where(JobCellRow.job_id == job_id)
                .order_by(JobCellRow.depth, JobCellRow.ordinal)
            )
            return [row_to_cell_record(r) for r in (await conn.execute(stmt)).mappings()]

        return await self._db.run(read)

    async def get_counts(self, job_id: JobId) -> JobCounts:
        """Counters read from rows: one statement for cells, one for results."""
        cell_stmt = (
            select(
                JobCellRow.status,
                JobCellRow.keyword,
                func.count().label("n"),
                func.count(JobCellRow.truncated_reason).label("truncated"),
            )
            .where(JobCellRow.job_id == job_id)
            .group_by(JobCellRow.status, JobCellRow.keyword)
        )
        new_flag = Business.first_seen_at >= JobRow.started_at
        result_stmt = (
            select(
                func.count(JobResultRow.business_id).label("total"),
                func.count(JobResultRow.business_id).filter(JobResultRow.in_area).label("in_area"),
                func.count(JobResultRow.business_id).filter(new_flag).label("new"),
            )
            .select_from(JobRow)
            .outerjoin(JobResultRow, JobResultRow.job_id == JobRow.id)
            .outerjoin(Business, Business.id == JobResultRow.business_id)
            .where(JobRow.id == job_id)
            .group_by(JobRow.id)
        )

        async def read(conn: AsyncConnection) -> JobCounts:
            results = (await conn.execute(result_stmt)).mappings().first()
            if results is None:
                raise NotFound(f"no job {job_id}")
            by_status: dict[CellStatus, int] = {}
            by_keyword: dict[str, int] = {}
            truncated = 0
            for row in (await conn.execute(cell_stmt)).mappings():
                status = CellStatus(row["status"])
                by_status[status] = by_status.get(status, 0) + row["n"]
                by_keyword[row["keyword"]] = by_keyword.get(row["keyword"], 0) + row["n"]
                truncated += row["truncated"]
            return JobCounts(
                cells=by_status,
                cells_by_keyword=by_keyword,
                cells_truncated=truncated,
                results_total=results["total"],
                results_in_area=results["in_area"],
                results_new=results["new"],
            )

        return await self._db.run(read)

    async def link_result(
        self, job_id: JobId, business_id: BusinessId, *, distance_m: float | None, in_area: bool
    ) -> bool:
        """Link a business to the job; ``True`` when the link is new. A known distance stays."""
        params = {
            "job_id": job_id,
            "business_id": business_id,
            "distance_m": distance_m,
            "in_area": in_area,
            "now": self._clock.now(),
        }
        sql = text(
            """
INSERT INTO job_result (job_id, business_id, distance_m, in_area, linked_at)
VALUES (:job_id, :business_id, :distance_m, :in_area, :now)
ON CONFLICT (job_id, business_id) DO UPDATE
SET distance_m = COALESCE(EXCLUDED.distance_m, job_result.distance_m),
    in_area = EXCLUDED.in_area
RETURNING (xmax = 0) AS inserted
"""
        )

        async def tx(conn: AsyncConnection) -> bool:
            return bool((await conn.execute(sql, params)).scalar_one())

        return await self._db.run(tx, retry_unique=True)

    async def list_detail_candidates(
        self, job_id: JobId, *, required: frozenset[str], recheck_after_s: int
    ) -> Sequence[tuple[BusinessId, Place]]:
        """In-area results missing a required field and not detail-checked recently."""
        columns = detail_columns(required)
        if not columns:
            return ()
        cutoff = self._clock.now() - timedelta(seconds=recheck_after_s)
        table = Business.__table__.c
        stmt = (
            select(*[table[name] for name in BUSINESS_COLUMNS])
            .join(JobResultRow, JobResultRow.business_id == Business.id)
            .where(
                JobResultRow.job_id == job_id,
                JobResultRow.in_area.is_(True),
                or_(*[table[c].is_(None) for c in columns]),
                or_(Business.detail_checked_at.is_(None), Business.detail_checked_at < cutoff),
            )
            .order_by(JobResultRow.distance_m.asc().nulls_last(), Business.id)
        )

        async def read(conn: AsyncConnection) -> list[tuple[BusinessId, Place]]:
            rows = (await conn.execute(stmt)).mappings()
            records = [row_to_record(r) for r in rows]
            return [(BusinessId(r.id), record_to_place(r)) for r in records if r.id is not None]

        return await self._db.run(read)

    async def reset_running_cells(self, job_id: JobId) -> int:
        """Return ``RUNNING`` cells to ``PENDING`` (resume) and count them."""
        stmt = (
            update(JobCellRow)
            .where(JobCellRow.job_id == job_id, JobCellRow.status == str(CellStatus.RUNNING))
            .values(status=str(CellStatus.PENDING), claimed_at=None)
        )

        async def tx(conn: AsyncConnection) -> int:
            return int((await conn.execute(stmt)).rowcount)

        return await self._db.run(tx)
