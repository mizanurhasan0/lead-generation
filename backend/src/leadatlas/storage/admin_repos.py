"""``PgExportRepo``: export records for 07 (07-CR1, 05-storage.md 2.10)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.enums import ExportFormat, ExportProfile, ExportStatus
from leadatlas.domain.errors import NotFound
from leadatlas.domain.ids import ExportId, UserId
from leadatlas.domain.models import ExportFile, LeadFilter, Page, PageRequest
from leadatlas.domain.ports import Clock
from leadatlas.storage import cursor
from leadatlas.storage.db import Database
from leadatlas.storage.mappers.text import ERROR_MAX, clip
from leadatlas.storage.paging import keyset_page
from leadatlas.storage.tables import ExportFileRow

EXPORT_SCOPE = cursor.CursorScope("export", "created_at", descending=True)
ACTIVE = (str(ExportStatus.PENDING), str(ExportStatus.RUNNING))
"""Statuses of an export still being attempted: they take ``set_running`` and ``set_failed``."""
COMPLETABLE = (*ACTIVE, str(ExportStatus.FAILED))
"""Statuses that take ``set_ready``: a failed export is completed by a whole file."""


def row_to_export(row: Mapping[Any, Any]) -> ExportFile:
    """An ``export_file`` row as ``ExportFile``."""
    return ExportFile.model_validate(
        {
            "id": row["id"],
            "status": row["status"],
            "fmt": row["format"],
            "profile": row["profile"],
            "filter": LeadFilter.model_validate(row["filter"]),
            "row_count": row["row_count"],
            "size_bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "path": row["path"],
            "error": row["error"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "finished_at": row["finished_at"],
            "expires_at": row["expires_at"],
        }
    )


class PgExportRepo:
    """``ExportRepo`` on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock, signing_key: bytes, *, count_cap: int):
        self._db = db
        self._clock = clock
        self._key = signing_key
        self._cap = count_cap

    async def create(
        self,
        flt: LeadFilter,
        fmt: ExportFormat,
        profile: ExportProfile,
        created_by: UserId | None,
    ) -> ExportFile:
        """Insert a ``PENDING`` export."""
        values = {
            "format": str(fmt),
            "profile": str(profile),
            "filter": flt.model_dump(mode="json"),
            "status": str(ExportStatus.PENDING),
            "created_by": created_by,
            "created_at": self._clock.now(),
        }

        async def tx(conn: AsyncConnection) -> ExportFile:
            stmt = insert(ExportFileRow).values(**values).returning(*ExportFileRow.__table__.c)
            return row_to_export((await conn.execute(stmt)).mappings().one())

        return await self._db.run(tx)

    async def get(self, export_id: ExportId) -> ExportFile | None:
        """The export, or ``None``."""

        async def read(conn: AsyncConnection) -> ExportFile | None:
            stmt = select(ExportFileRow.__table__).where(ExportFileRow.id == export_id)
            row = (await conn.execute(stmt)).mappings().first()
            return None if row is None else row_to_export(row)

        return await self._db.run(read)

    async def _set(self, export_id: ExportId, allowed: Sequence[str], **values: Any) -> bool:
        """Update the export in place when its status is one of ``allowed``.

        The condition is part of the ``UPDATE``, so of two deliveries racing on one export only
        the first changes it. Return whether the export was changed: a row that stayed as it
        was is final, or unknown, in which case ``NotFound`` is raised.
        """
        stmt = (
            update(ExportFileRow)
            .where(ExportFileRow.id == export_id, ExportFileRow.status.in_(allowed))
            .values(**values)
        )

        async def tx(conn: AsyncConnection) -> int:
            return int((await conn.execute(stmt)).rowcount)

        if await self._db.run(tx) != 0:
            return True
        known = select(ExportFileRow.id).where(ExportFileRow.id == export_id)

        async def read(conn: AsyncConnection) -> bool:
            return (await conn.execute(known)).first() is not None

        if not await self._db.run(read):
            msg = f"no export {export_id}"
            raise NotFound(msg)
        return False

    async def set_running(self, export_id: ExportId) -> bool:
        """Mark a ``PENDING`` or ``RUNNING`` export ``RUNNING``; ``False`` when it is failed,
        ready or expired, which is then left as it is."""
        return await self._set(export_id, ACTIVE, status=str(ExportStatus.RUNNING))

    async def set_ready(  # noqa: PLR0913 - signature fixed by 01-contracts.md section 4.6
        self,
        export_id: ExportId,
        *,
        row_count: int,
        size_bytes: int,
        sha256: str,
        path: str,
        expires_at: datetime,
    ) -> bool:
        """Mark a pending, running or failed export ``READY`` with its finished file.

        Return whether the export was changed: ``False`` when it is already ready (the first
        recorded file stands) or expired.
        """
        return await self._set(
            export_id,
            COMPLETABLE,
            status=str(ExportStatus.READY),
            row_count=row_count,
            size_bytes=size_bytes,
            sha256=sha256,
            path=path,
            expires_at=expires_at,
            finished_at=self._clock.now(),
            error=None,
        )

    async def set_failed(self, export_id: ExportId, error: str) -> bool:
        """Mark a ``PENDING`` or ``RUNNING`` export ``FAILED`` with a short error text.

        Return whether the export was changed: ``False`` when it is failed (its first error
        stands), ready or expired.
        """
        return await self._set(
            export_id,
            ACTIVE,
            status=str(ExportStatus.FAILED),
            error=clip(error, ERROR_MAX),
            finished_at=self._clock.now(),
        )

    async def list(self, page: PageRequest) -> Page[ExportFile]:
        """Exports newest first with keyset cursors."""
        return await keyset_page(
            self._db,
            self._key,
            EXPORT_SCOPE,
            page,
            table=ExportFileRow,
            mapper=row_to_export,
            count_cap=self._cap,
        )

    async def count_active(self, user_id: UserId | None) -> int:
        """How many exports of the user are ``PENDING`` or ``RUNNING``."""
        stmt = select(func.count()).where(
            ExportFileRow.status.in_(ACTIVE), ExportFileRow.created_by.is_not_distinct_from(user_id)
        )

        async def read(conn: AsyncConnection) -> int:
            return int((await conn.execute(stmt)).scalar_one())

        return await self._db.run(read)

    async def list_stale_running(self, before: datetime) -> Sequence[ExportFile]:
        """``RUNNING`` exports created before ``before``, oldest first."""
        stmt = (
            select(ExportFileRow.__table__)
            .where(
                ExportFileRow.status == str(ExportStatus.RUNNING),
                ExportFileRow.created_at < before,
            )
            .order_by(ExportFileRow.created_at, ExportFileRow.id)
        )

        async def read(conn: AsyncConnection) -> list[ExportFile]:
            return [row_to_export(r) for r in (await conn.execute(stmt)).mappings()]

        return await self._db.run(read)
