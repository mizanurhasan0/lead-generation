"""Writes of ``open_place``: an area is replaced in one transaction or not at all."""

from collections.abc import Callable, Iterable, Sequence

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain import Clock, OpenDataUnavailable, OpenPlace
from leadatlas.storage.db import Database
from leadatlas.storage.tables import OpenPlaceRow

type Batches = Callable[[], Iterable[Sequence[OpenPlace]]]

_UPDATED = (
    "source", "area", "name", "category", "category_path", "address", "lat", "lng", "phone_e164",
    "phone_line_type", "email", "website_url", "social_url", "confidence", "imported_at",
)  # fmt: skip


def _values(place: OpenPlace, area: str, now: object) -> dict[str, object]:
    phone = place.phone
    return {
        "source_id": place.source_id,
        "source": place.source.value,
        "area": area,
        "name": place.name,
        "category": place.category,
        "category_path": place.category_path,
        "address": place.address,
        "lat": place.location.lat,
        "lng": place.location.lng,
        "phone_e164": None if phone is None else phone.e164,
        "phone_line_type": None if phone is None else phone.line_type.value,
        "email": place.email,
        "website_url": place.website_url,
        "social_url": place.social_url,
        "confidence": place.confidence,
        "imported_at": now,
    }


class PgOpenPlaceRepo:
    """Open-data places on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def replace_area(self, area: str, batches: Batches) -> int:
        """Replace everything stored for ``area``; an empty input keeps the old rows.

        ``batches`` is a factory so a retried transaction reads the input again from the start.
        """
        now = self._clock.now()

        async def work(conn: AsyncConnection) -> int:
            await conn.execute(delete(OpenPlaceRow).where(OpenPlaceRow.area == area))
            statement = insert(OpenPlaceRow)
            statement = statement.on_conflict_do_update(
                index_elements=["source_id"],
                set_={name: getattr(statement.excluded, name) for name in _UPDATED},
            )
            count = 0
            for batch in batches():
                await conn.execute(statement, [_values(p, area, now) for p in batch])
                count += len(batch)
            if count == 0:
                msg = "no usable places in the data; the earlier import was kept"
                raise OpenDataUnavailable(msg)
            return count

        return await self._db.run(work)
