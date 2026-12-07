"""Lead read model: keyset pages, batched contact loading, server-side-cursor stream (05 8.2).

A page costs exactly two statements (leads, then all their contacts), plus the count when a
total is requested. ``stream`` holds at most one chunk in memory.
"""

import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.models import LeadFilter, LeadView, Page, PageRequest
from leadatlas.storage import cursor
from leadatlas.storage.db import Database, QueryTimeoutError
from leadatlas.storage.lead_query import (
    SORT_KEY,
    contacts_statement,
    count_statement,
    ordered_leads,
    page_statement,
)
from leadatlas.storage.mappers.lead import WEBSITE_PREFIX, row_to_lead
from leadatlas.storage.mappers.website import row_to_stored_contact
from leadatlas.storage.website_rules import StoredContact

COUNT_TIMEOUT = "2s"

type ContactsBySite = Mapping[uuid.UUID, Sequence[StoredContact]]


async def load_contacts(conn: AsyncConnection, rows: Sequence[RowMapping]) -> ContactsBySite:
    """Current contacts of every website in ``rows``, grouped by website id (one statement)."""
    ids = sorted({r[f"{WEBSITE_PREFIX}id"] for r in rows if r[f"{WEBSITE_PREFIX}id"] is not None})
    if not ids:
        return {}
    grouped: dict[uuid.UUID, list[StoredContact]] = defaultdict(list)
    for row in (await conn.execute(contacts_statement(ids))).mappings():
        grouped[row["website_id"]].append(row_to_stored_contact(row))
    return grouped


def _cursor_value(value: Any) -> cursor.KeyValue:
    if isinstance(value, int | float | str | datetime) and not isinstance(value, bool):
        return value
    msg = f"unexpected sort key type {type(value).__name__}"
    raise TypeError(msg)


def capped_total(count: int, cap: int) -> tuple[int, bool]:
    """``(total, is_lower_bound)``: above ``cap`` the total is ``cap`` and a lower bound."""
    if count > cap:
        return cap, True
    return count, False


class LeadReader:
    """Runs the lead page, count and stream queries for ``PgBusinessRepo``."""

    def __init__(self, db: Database, signing_key: bytes, *, count_cap: int, chunk_rows: int):
        self._db = db
        self._key = signing_key
        self._cap = count_cap
        self._chunk = chunk_rows

    async def page(self, flt: LeadFilter, request: PageRequest) -> Page[LeadView]:
        """One keyset page of leads; the total only on the first page when requested."""
        scope = cursor.lead_scope(flt)
        after = None
        if request.cursor is not None:
            kind = cursor.SORT_KEY_KIND[flt.sort]
            after = cursor.decode(self._key, request.cursor, scope, kind)

        async def read(conn: AsyncConnection) -> tuple[Sequence[RowMapping], ContactsBySite]:
            result = await conn.execute(page_statement(flt, after, request.limit))
            rows = result.mappings().all()[: request.limit + 1]
            return rows, await load_contacts(conn, rows[: request.limit])

        rows, contacts = await self._db.run(read)
        items = tuple(row_to_lead(r, contacts) for r in rows[: request.limit])
        next_cursor = None
        if len(rows) > request.limit:
            last = rows[request.limit - 1]
            pos = cursor.Position(_cursor_value(last[SORT_KEY]), last["id"])
            next_cursor = cursor.encode(self._key, scope, pos)
        total, lower_bound = None, False
        if request.with_total and request.cursor is None:
            counted = await self.count(flt)
            if counted is not None:
                total, lower_bound = counted
        return Page[LeadView](
            items=items, next_cursor=next_cursor, total=total, total_is_lower_bound=lower_bound
        )

    async def count(self, flt: LeadFilter) -> tuple[int, bool] | None:
        """Capped total in its own transaction; ``None`` when it hits the 2 s timeout."""

        async def run_count(conn: AsyncConnection) -> int:
            await conn.execute(text(f"SET LOCAL statement_timeout = '{COUNT_TIMEOUT}'"))
            return int((await conn.execute(count_statement(flt, self._cap))).scalar_one())

        try:
            count = await self._db.run(run_count, read_only=True)
        except QueryTimeoutError:
            return None
        return capped_total(count, self._cap)

    async def get(self, flt: LeadFilter) -> LeadView | None:
        """The single lead selected by ``flt`` (used with ``business_ids``)."""
        page = await self.page(flt, PageRequest(limit=1))
        return page.items[0] if page.items else None

    async def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        """Every matching lead in sort order from one ``REPEATABLE READ`` snapshot."""
        stmt = ordered_leads(flt, None).execution_options(yield_per=self._chunk)
        async with self._db.snapshot() as conn:
            result = await conn.stream(stmt)
            try:
                async for chunk in result.mappings().partitions(self._chunk):
                    contacts = await load_contacts(conn, chunk)
                    for row in chunk:
                        yield row_to_lead(row, contacts)
            finally:
                await result.close()
