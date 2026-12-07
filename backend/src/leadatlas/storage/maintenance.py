"""``PgMaintenanceRepo``: purges, e-mail erasure and the retention sweep (05-storage.md 12).

Phase 1 scope: ``audit_log``, ``suppression``, ``session`` and the encrypted columns arrive with
08/10, so no audit row is written, ``forget_email(suppress=True)`` is refused, sessions are not
swept and ``reencrypt_secrets`` has nothing to rewrite.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.enums import JobStatus
from leadatlas.domain.errors import Conflict, InvalidInput, NotFound
from leadatlas.domain.ids import BusinessId, JobId
from leadatlas.domain.models import SweepResult
from leadatlas.storage.db import Database
from leadatlas.storage.tables import (
    BlockEventRow,
    BreakerStateRow,
    Business,
    ContactRow,
    ExportFileRow,
    GeocodeCacheRow,
    JobResultRow,
    JobRow,
    Website,
)
from leadatlas.storage.website_repo import recount_statement

PURGE_BATCH = 500
LONG_TIMEOUT = text("SET LOCAL statement_timeout = '120s'")  # 05 section 10
SITE_BREAKER_IDLE = timedelta(hours=1)
BLOCK_EVENT_RETENTION = timedelta(days=30)
SITE_PREFIX = "site:%"


async def purge_businesses(conn: AsyncConnection, ids: Sequence[uuid.UUID]) -> int:
    """Delete businesses (cascade: results, scores, merges) and websites left orphaned."""
    if not ids:
        return 0
    stmt = delete(Business).where(Business.id.in_(list(ids))).returning(Business.website_domain)
    rows = list((await conn.execute(stmt)).scalars())
    domains = sorted({d for d in rows if d is not None})
    if domains:
        still_used = exists().where(Business.website_domain == Website.domain)
        await conn.execute(delete(Website).where(Website.domain.in_(domains), ~still_used))
    return len(rows)


class PgMaintenanceRepo:
    """``MaintenanceRepo`` on PostgreSQL."""

    def __init__(self, db: Database, *, contact_retention_days: int, geocode_ttl_s: int) -> None:
        self._db = db
        self._contact_retention = timedelta(days=contact_retention_days)
        self._geocode_ttl = timedelta(seconds=geocode_ttl_s)

    async def purge_business(self, business_id: BusinessId) -> bool:
        """Delete the business and its orphaned website; ``False`` if it did not exist."""

        async def tx(conn: AsyncConnection) -> int:
            await conn.execute(LONG_TIMEOUT)
            return await purge_businesses(conn, [business_id])

        return await self._db.run(tx) > 0

    async def purge_job(self, job_id: JobId, *, delete_businesses: bool) -> int:
        """Delete the job; first, optionally, its businesses linked to no other job.

        Businesses go in batches of 500, one transaction each. A running job raises ``Conflict``.
        """

        async def check(conn: AsyncConnection) -> None:
            status = (
                await conn.execute(select(JobRow.status).where(JobRow.id == job_id))
            ).scalar_one_or_none()
            if status is None:
                raise NotFound(f"no job {job_id}")
            if status == str(JobStatus.RUNNING):
                raise Conflict(f"job {job_id} is running")

        await self._db.run(check)
        deleted = 0
        while delete_businesses:
            batch = await self._db.run(lambda conn: self._purge_batch(conn, job_id))
            deleted += batch
            if batch < PURGE_BATCH:
                break

        async def drop(conn: AsyncConnection) -> None:
            await conn.execute(LONG_TIMEOUT)
            await conn.execute(delete(JobRow).where(JobRow.id == job_id))

        await self._db.run(drop)
        return deleted

    async def _purge_batch(self, conn: AsyncConnection, job_id: JobId) -> int:
        await conn.execute(LONG_TIMEOUT)
        other = JobResultRow.__table__.alias("other")
        elsewhere = exists().where(
            other.c.business_id == JobResultRow.business_id, other.c.job_id != job_id
        )
        stmt = (
            select(JobResultRow.business_id)
            .where(JobResultRow.job_id == job_id, ~elsewhere)
            .order_by(JobResultRow.business_id)
            .limit(PURGE_BATCH)
        )
        ids = list((await conn.execute(stmt)).scalars())
        return await purge_businesses(conn, ids)

    async def forget_email(self, email: str, *, suppress: bool) -> int:
        """Hard-delete every contact with ``email`` and recompute the website counters."""
        if suppress:
            msg = "suppression is not available before the outreach phase (10-outreach.md)"
            raise InvalidInput(msg)
        stmt = (
            delete(ContactRow)
            .where(ContactRow.kind == "email", ContactRow.value == email.strip().lower())
            .returning(ContactRow.website_id)
        )

        async def tx(conn: AsyncConnection) -> int:
            sites = list((await conn.execute(stmt)).scalars())
            if sites:
                await conn.execute(recount_statement(sorted(set(sites))))
            return len(sites)

        return await self._db.run(tx)

    async def sweep(self, now: datetime) -> SweepResult:
        """Delete expired exports, idle site breakers, old retired contacts, stale geocodes and
        old block events in one transaction; return counts and the expired export paths."""

        async def tx(conn: AsyncConnection) -> SweepResult:
            await conn.execute(LONG_TIMEOUT)
            expired = delete(ExportFileRow).where(ExportFileRow.expires_at < now)
            exports = list((await conn.execute(expired.returning(ExportFileRow.path))).scalars())
            counts = {"exports": len(exports)}
            stmts = {
                "breakers": delete(BreakerStateRow).where(
                    BreakerStateRow.target.like(SITE_PREFIX),
                    func.greatest(BreakerStateRow.updated_at, BreakerStateRow.open_until)
                    < now - SITE_BREAKER_IDLE,
                ),
                "contacts": delete(ContactRow).where(
                    ContactRow.retired_at < now - self._contact_retention
                ),
                "geocode": delete(GeocodeCacheRow).where(
                    GeocodeCacheRow.fetched_at < now - 2 * self._geocode_ttl
                ),
                "block_events": delete(BlockEventRow).where(
                    BlockEventRow.observed_at < now - BLOCK_EVENT_RETENTION
                ),
            }
            for name, stmt in stmts.items():
                counts[name] = int((await conn.execute(stmt)).rowcount)
            paths = tuple(sorted(p for p in exports if p is not None))
            return SweepResult(counts=counts, expired_export_paths=paths)

        return await self._db.run(tx)

    async def reencrypt_secrets(self) -> int:
        """Phase 1 stores no encrypted column, so nothing is rewritten."""
        return 0
