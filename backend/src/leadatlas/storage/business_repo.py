"""``PgBusinessRepo``: dedup upsert with advisory and row locks, reads (05-storage.md 3, 4, 8).

The upsert is one ``READ COMMITTED`` transaction: advisory locks on every identity key in one
global order, ``SELECT … FOR UPDATE`` of the candidates in ``(first_seen_at, id)`` order, an
optional row merge, then one ``INSERT`` or ``UPDATE``.
"""

import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from sqlalchemy import Text, cast, delete, func, insert, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.enums import WebsiteKind
from leadatlas.domain.errors import InvalidInput, NotFound
from leadatlas.domain.ids import BusinessId
from leadatlas.domain.models import LeadFilter, LeadView, Page, PageRequest, PhoneNumber, Place
from leadatlas.domain.ports import Clock, UpsertResult
from leadatlas.storage.db import Database
from leadatlas.storage.identity import lock_keys, record_id_keys, resolve
from leadatlas.storage.lead_read import LeadReader
from leadatlas.storage.mappers.business import (
    business_id_of,
    place_to_record,
    record_to_values,
    row_to_record,
)
from leadatlas.storage.merge import changed_fields, created_fields, fold_rows, merge_business
from leadatlas.storage.records import BUSINESS_COLUMNS, BusinessRecord
from leadatlas.storage.tables import Business, BusinessMerge, JobResultRow

_LOCK = text("SELECT pg_advisory_xact_lock(:k)")


def candidates_statement(incoming: BusinessRecord) -> Any:
    """Rows sharing any identity key with ``incoming``, locked in ``(first_seen_at, id)`` order."""
    conditions = [
        getattr(Business, kind) == getattr(incoming, kind)
        for kind in ("place_id", "cid", "data_id")
        if getattr(incoming, kind) is not None
    ]
    if incoming.fingerprint is not None:
        conditions.append(Business.fingerprint == incoming.fingerprint)
    keys = record_id_keys(incoming)
    if keys:
        conditions.append(Business.prior_ids.overlap(cast(list(keys), ARRAY(Text()))))
    table = Business.__table__.c
    return (
        select(*[table[name] for name in BUSINESS_COLUMNS])
        .where(or_(*conditions))
        .order_by(Business.first_seen_at, Business.id)
        .with_for_update()
    )


def resolved_id(business_id: uuid.UUID) -> Any:
    """``business_id``, or the survivor it was merged into (``business_merge`` is one hop)."""
    merged = select(BusinessMerge.new_id).where(BusinessMerge.old_id == business_id)
    return func.coalesce(merged.scalar_subquery(), literal(business_id, Business.id.type))


class PgBusinessRepo:
    """``BusinessRepo`` on PostgreSQL."""

    def __init__(self, db: Database, reader: LeadReader, clock: Clock) -> None:
        self._db = db
        self._reader = reader
        self._clock = clock

    async def upsert(
        self,
        place: Place,
        phone: PhoneNumber | None,
        website_kind: WebsiteKind,
        *,
        website_domain: str | None = None,
    ) -> UpsertResult:
        """Insert or merge ``place`` (05 3.3); never replaces a stored value with ``None``."""
        incoming = place_to_record(place, phone, website_kind, website_domain)
        if not record_id_keys(incoming) and incoming.fingerprint is None:
            msg = "a place needs a Google id or an address/location for its fingerprint"
            raise InvalidInput(msg)

        async def tx(conn: AsyncConnection) -> UpsertResult:
            return await self._upsert(conn, incoming)

        return await self._db.run(tx, retry_unique=True)

    async def _upsert(self, conn: AsyncConnection, incoming: BusinessRecord) -> UpsertResult:
        for key in lock_keys(record_id_keys(incoming), incoming.fingerprint):
            await conn.execute(_LOCK, {"k": key})
        rows = (await conn.execute(candidates_statement(incoming))).mappings().all()
        resolution = resolve(incoming, [row_to_record(r) for r in rows])
        now = self._clock.now()
        if resolution.target is None:
            rec = replace(incoming, updated_at=now)
            stmt = insert(Business).values(**record_to_values(rec)).returning(Business.id)
            new_id = (await conn.execute(stmt)).scalar_one()
            return UpsertResult(
                business_id=BusinessId(new_id), created=True, changed_fields=created_fields(rec)
            )
        target = resolution.target
        target_id = business_id_of(target)
        base = target
        if resolution.merge_away:
            base = fold_rows(target, resolution.merge_away)
            others = [business_id_of(r) for r in resolution.merge_away]
            await merge_rows(conn, target_id, others, now)
        merged, changed = merge_business(base, incoming, now)
        if resolution.merge_away:
            changed = changed_fields(target, merged) | {"ids"}
            merged = replace(merged, updated_at=now)
        values = record_to_values(merged)
        del values["id"]
        await conn.execute(update(Business).where(Business.id == target_id).values(**values))
        return UpsertResult(
            business_id=BusinessId(target_id), created=False, changed_fields=changed
        )

    async def get(self, business_id: BusinessId) -> LeadView | None:
        """The lead with profile ``default``; a merged-away id resolves to its survivor."""

        async def find(conn: AsyncConnection) -> uuid.UUID:
            value = (await conn.execute(select(resolved_id(business_id)))).scalar_one()
            return uuid.UUID(str(value))

        target = await self._db.run(find)
        flt = LeadFilter(business_ids=frozenset({BusinessId(target)}))
        return await self._reader.get(flt)

    async def search(self, flt: LeadFilter, page: PageRequest) -> Page[LeadView]:
        """One keyset page of leads matching ``flt``."""
        return await self._reader.page(flt, page)

    def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        """Every matching lead from one snapshot, one chunk in memory at a time."""
        return self._reader.stream(flt)

    async def mark_detail_checked(self, business_id: BusinessId, at: datetime) -> None:
        """Record a clean detail lookup; the stored time never moves backwards."""

        async def tx(conn: AsyncConnection) -> int:
            stmt = (
                update(Business)
                .where(Business.id == resolved_id(business_id))
                .values(
                    detail_checked_at=func.greatest(
                        func.coalesce(Business.detail_checked_at, at), at
                    )
                )
            )
            return (await conn.execute(stmt)).rowcount

        if await self._db.run(tx) == 0:
            msg = f"no business {business_id}"
            raise NotFound(msg)


async def merge_rows(
    conn: AsyncConnection, survivor: uuid.UUID, others: Sequence[uuid.UUID], now: datetime
) -> None:
    """Re-point dependents of ``others`` to ``survivor`` and delete them (05 3.4 steps 3, 4).

    Runs before the survivor update because the unique indexes are not deferrable.
    """
    copied = select(
        JobResultRow.job_id,
        literal(survivor, JobResultRow.business_id.type),
        JobResultRow.distance_m,
        JobResultRow.in_area,
        JobResultRow.linked_at,
    ).where(JobResultRow.business_id.in_(list(others)))
    cols = ["job_id", "business_id", "distance_m", "in_area", "linked_at"]
    await conn.execute(pg_insert(JobResultRow).from_select(cols, copied).on_conflict_do_nothing())
    await conn.execute(
        update(BusinessMerge).where(BusinessMerge.new_id.in_(list(others))).values(new_id=survivor)
    )
    await conn.execute(
        insert(BusinessMerge),
        [{"old_id": old, "new_id": survivor, "merged_at": now} for old in others],
    )
    await conn.execute(delete(Business).where(Business.id.in_(list(others))))
