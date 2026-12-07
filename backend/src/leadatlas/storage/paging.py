"""Keyset paging over ``(created_at DESC, id DESC)`` for jobs and exports (05-storage.md 8.4)."""

from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import bindparam, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.models import Page, PageRequest
from leadatlas.storage import cursor
from leadatlas.storage.db import Database


async def keyset_page[T](  # noqa: PLR0913 - keyword-only wiring of one generic helper
    db: Database,
    signing_key: bytes,
    scope: cursor.CursorScope,
    page: PageRequest,
    *,
    table: Any,
    mapper: Callable[[Mapping[Any, Any]], T],
    count_cap: int,
) -> Page[T]:
    """One page newest first; ``total`` (capped) only on the first page when requested."""
    after = None if page.cursor is None else cursor.decode(signing_key, page.cursor, scope, "ts")

    async def read(conn: AsyncConnection) -> tuple[list[T], Any, int | None]:
        stmt = select(table.__table__)
        if after is not None:
            key = bindparam("cursor_key", after.key, type_=table.created_at.type)
            ident = bindparam("cursor_id", after.id, type_=table.id.type)
            stmt = stmt.where(tuple_(table.created_at, table.id) < tuple_(key, ident))
        stmt = stmt.order_by(table.created_at.desc(), table.id.desc()).limit(page.limit + 1)
        rows = (await conn.execute(stmt)).mappings().all()
        total = None
        if page.with_total and page.cursor is None:
            inner = select(table.id).limit(count_cap + 1).subquery()
            total = int((await conn.execute(select(func.count()).select_from(inner))).scalar_one())
        last = rows[page.limit - 1] if len(rows) > page.limit else None
        return [mapper(r) for r in rows[: page.limit]], last, total

    items, last, total = await db.run(read)
    next_cursor = None
    if last is not None:
        pos = cursor.Position(last["created_at"], last["id"])
        next_cursor = cursor.encode(signing_key, scope, pos)
    lower_bound = total is not None and total > count_cap
    if total is not None:
        total = min(total, count_cap)
    return Page[T](
        items=tuple(items), next_cursor=next_cursor, total=total, total_is_lower_bound=lower_bound
    )
