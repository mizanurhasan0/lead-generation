"""Reads the combined lead board (Google leads and open-data places), paged in SQL.

The merge rule and the SQL are in ``lead_board_sql``.
"""

import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain import (
    CategoryCount,
    GeoPoint,
    LeadBoardPage,
    LeadBoardQuery,
    LeadBoardRow,
    LeadBoardSort,
    LeadSourceFilter,
    area_by_key,
    understand_category,
)
from leadatlas.storage.db import Database
from leadatlas.storage.lead_board_geo import areas_sql, distance_sql
from leadatlas.storage.lead_board_sql import BOARD

STREAM_BATCH: Final = 500
FACETS: Final = 14
_TEXT_WORDS: Final = 8

_ORDER: Final[Mapping[LeadBoardSort, str]] = {
    LeadBoardSort.PRIORITY: (
        "(NOT has_own_site AND phone_type IS NOT DISTINCT FROM 'mobile') DESC, "
        "(source = 'google') DESC, score DESC NULLS LAST, review_count DESC NULLS LAST, "
        "(email IS NOT NULL) DESC, confidence DESC NULLS LAST"
    ),
    LeadBoardSort.REVIEWS: "review_count DESC NULLS LAST, confidence DESC NULLS LAST",
    LeadBoardSort.RATING: "rating DESC NULLS LAST, review_count DESC NULLS LAST",
}


def _like(value: str) -> str:
    escaped = value.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _whole(terms: Sequence[str]) -> str:
    """Any of ``terms`` as whole words, plural or not."""
    return rf"\m(?:{'|'.join(map(re.escape, terms))})(?:s|es)?(?![[:alnum:]])"


def _category(phrase: str, params: dict[str, object]) -> str:
    """The clause for a typed kind of business; its regular expressions go into ``params``.

    With a known kind, the other words may be in the name too: "chinese restaurant" finds
    "Chinese Garden" filed as a plain restaurant. Unknown words alone stay with the category,
    so "bar" never finds "Barber Shop".
    """
    alternatives: list[str] = []
    for i, group in enumerate(understand_category(phrase)):
        patterns = [rf"\m{re.escape(word)}" for word in group.starts]
        patterns += [_whole((word,)) for word in group.words]
        names = [f"category_{i}_{j}" for j in range(len(patterns))]
        params.update(zip(names, patterns, strict=True))
        where = (
            "(category_text ~ :{0} OR search_text ~ :{0})"
            if group.any_of
            else "category_text ~ :{0}"
        )
        clauses = [where.format(name) for name in names]
        if group.any_of:
            params[f"category_{i}"] = _whole(group.any_of)
            clauses.append(f"category_text ~ :category_{i}")
        alternatives.append(" AND ".join(clauses))
    return "(" + " OR ".join(f"({a})" for a in alternatives) + ")" if alternatives else "false"


def _where(query: LeadBoardQuery) -> tuple[str, dict[str, object]]:
    clauses = ["(source = 'google' OR confidence IS NULL OR confidence >= :min_confidence)"]
    params: dict[str, object] = {"min_confidence": query.min_confidence}
    if query.source is not LeadSourceFilter.ALL:
        clauses.append("source = :source")
        params["source"] = query.source.value
    for i, word in enumerate((query.text or "").split()[:_TEXT_WORDS]):  # name, address or kind
        clauses.append(f"(search_text LIKE :text_{i} OR category_text LIKE :text_{i})")
        params[f"text_{i}"] = _like(word)
    if query.areas:
        areas = tuple(a for key in query.areas if (a := area_by_key(key)) is not None)
        clauses.append(areas_sql(areas, params))
    if query.category and query.category.strip():
        clauses.append(_category(query.category, params))
    if query.only:
        clauses.append("lower(category) = :only")
        params["only"] = query.only.strip().lower()
    for i, name in enumerate(query.exclude):  # a chain such as KFC, by part of its name
        clauses.append(f"lower(name) NOT LIKE :exclude_{i}")
        params[f"exclude_{i}"] = _like(name)
    for value, clause in (
        (query.min_rating, "rating >= :min_rating"),
        (query.min_reviews, "review_count >= :min_reviews"),
    ):
        if value is not None:  # a lead without the number is not known to reach it
            clauses.append(clause)
            params[clause.rsplit(":", 1)[1]] = value
    flags = (
        (query.mobile_only, "phone_type IS NOT DISTINCT FROM 'mobile'"),
        (query.has_social, "social_url IS NOT NULL"),
        (query.has_phone, "phone IS NOT NULL"),
        (query.has_email, "email IS NOT NULL"),
        (query.has_website, "has_own_site"),
        (query.no_website, "NOT has_own_site"),
    )
    clauses += [clause for wanted, clause in flags if wanted]
    return " AND ".join(clauses), params


def _shown(query: LeadBoardQuery, params: dict[str, object]) -> tuple[str, str]:
    """The select list and the order, with the distance from the query's reference point."""
    order = _ORDER[
        query.sort if query.sort is not LeadBoardSort.DISTANCE else LeadBoardSort.PRIORITY
    ]
    reference = query.reference
    if reference is None:
        return "*, NULL::float8 AS distance_km", f"{order}, name, key"
    distance = distance_sql("ref", *reference, params)
    if query.sort is LeadBoardSort.DISTANCE:
        order = f"distance_km NULLS LAST, {order}"
    return f"*, round(({distance})::numeric, 2)::float8 AS distance_km", f"{order}, name, key"


def _row(row: Mapping[str, object]) -> LeadBoardRow:
    hidden = {"lat", "lng", "category_text", "search_text", "score_parts"}
    values = {k: v for k, v in row.items() if k not in hidden}
    parts = row["score_parts"]
    if isinstance(parts, str):
        parts = json.loads(parts)
    if isinstance(parts, list):
        values["score_reasons"] = tuple(f"{p['points']:+d}  {p['reason']}" for p in parts)
    if row["lat"] is not None:
        values["location"] = GeoPoint.model_validate({"lat": row["lat"], "lng": row["lng"]})
    return LeadBoardRow.model_validate(values)


class PgLeadBoard:
    """Read side of the board. ``profile`` is the score shown for Google leads."""

    def __init__(self, db: Database, profile: str) -> None:
        self._db = db
        self._profile = profile

    async def page(self, query: LeadBoardQuery) -> LeadBoardPage:
        """One page of leads and the counts over every match."""
        where, params = _where(query)
        params["profile"] = self._profile
        counts_sql = text(
            f"{BOARD} SELECT count(*), count(phone), count(email), "  # noqa: S608
            f"count(*) FILTER (WHERE NOT has_own_site) FROM board WHERE {where}"
        )

        every, every_params = _where(query.model_copy(update={"only": None}))
        every_params["profile"] = self._profile
        facets_sql = text(
            f"{BOARD} SELECT lower(category) AS name, count(*) AS count FROM board "  # noqa: S608
            f"WHERE {every} AND category IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {FACETS}"
        )

        async def work(conn: AsyncConnection) -> LeadBoardPage:
            total, phones, emails, no_site = (await conn.execute(counts_sql, params)).one()
            facets = (await conn.execute(facets_sql, every_params)).mappings()
            categories = tuple(CategoryCount.model_validate(dict(f)) for f in facets)
            rows = await self._rows(conn, query, query.limit, query.offset)
            return LeadBoardPage(
                rows=rows,
                total=total,
                with_phone=phones,
                with_email=emails,
                no_website=no_site,
                categories=categories,
            )

        return await self._db.run(work, isolation="REPEATABLE READ", read_only=True)

    async def stream(
        self, query: LeadBoardQuery, batch: int = STREAM_BATCH
    ) -> AsyncIterator[Sequence[LeadBoardRow]]:
        """Every match, in board order and in batches, from one snapshot; paging is ignored."""
        where, params = _where(query)
        params["profile"] = self._profile
        shown, order = _shown(query, params)
        sql = text(
            f"{BOARD} SELECT {shown} FROM board WHERE {where} "  # noqa: S608 - constants only
            f"ORDER BY {order}"
        )
        async with self._db.snapshot() as conn:
            result = await conn.stream(sql, params)
            async for part in result.mappings().partitions(batch):
                yield tuple(_row(dict(r)) for r in part)

    async def categories(self, limit: int = 300) -> tuple[str, ...]:
        """The most common categories of both sources, for suggestions."""
        sql = text(
            "SELECT category FROM (SELECT lower(primary_category) AS category FROM business "
            "UNION ALL SELECT category FROM open_place) c WHERE category IS NOT NULL "
            "GROUP BY category ORDER BY count(*) DESC, category LIMIT :limit"
        )

        async def work(conn: AsyncConnection) -> tuple[str, ...]:
            return tuple((await conn.execute(sql, {"limit": limit})).scalars())

        return await self._db.run(work, read_only=True)

    async def _rows(
        self, conn: AsyncConnection, query: LeadBoardQuery, limit: int, offset: int
    ) -> tuple[LeadBoardRow, ...]:
        where, params = _where(query)
        params |= {"profile": self._profile, "limit": limit, "offset": offset}
        shown, order = _shown(query, params)
        sql = text(
            f"{BOARD} SELECT {shown} FROM board WHERE {where} "  # noqa: S608 - constants only
            f"ORDER BY {order} LIMIT :limit OFFSET :offset"
        )
        result = await conn.execute(sql, params)
        return tuple(_row(dict(r)) for r in result.mappings())
