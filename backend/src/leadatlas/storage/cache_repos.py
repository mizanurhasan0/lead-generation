"""``PgGeocodeCache`` (05-storage.md 7; 03-CCR-6). Ages are measured on the injected clock."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.models import GeoArea
from leadatlas.domain.ports import Clock
from leadatlas.storage.db import Database
from leadatlas.storage.mappers.text import TEXT_MAX, clip
from leadatlas.storage.tables import GeocodeCacheRow


def area_to_row(key: str, area: GeoArea) -> dict[str, Any]:
    """Column values of a ``geocode_cache`` row (without ``fetched_at``)."""
    return {
        "key": key,
        "name": clip(area.name, TEXT_MAX),
        "source": area.source,
        "center_lat": area.center.lat,
        "center_lng": area.center.lng,
        "min_lat": area.bbox.min_lat,
        "min_lng": area.bbox.min_lng,
        "max_lat": area.bbox.max_lat,
        "max_lng": area.bbox.max_lng,
        "country_code": area.country_code,
        "radius_m": area.radius_m,
    }


def row_to_area(row: Mapping[Any, Any]) -> GeoArea:
    """A cached row as ``GeoArea``."""
    return GeoArea.model_validate(
        {
            "name": row["name"],
            "center": {"lat": row["center_lat"], "lng": row["center_lng"]},
            "bbox": {
                "min_lat": row["min_lat"],
                "min_lng": row["min_lng"],
                "max_lat": row["max_lat"],
                "max_lng": row["max_lng"],
            },
            "country_code": row["country_code"],
            "radius_m": row["radius_m"],
            "source": row["source"],
        }
    )


class PgGeocodeCache:
    """``GeocodeCache`` on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def get(self, key: str, max_age_s: int) -> GeoArea | None:
        """The cached area when it is at most ``max_age_s`` old."""
        oldest = self._clock.now() - timedelta(seconds=max_age_s)
        stmt = select(GeocodeCacheRow.__table__).where(
            GeocodeCacheRow.key == key, GeocodeCacheRow.fetched_at >= oldest
        )

        async def read(conn: AsyncConnection) -> GeoArea | None:
            row = (await conn.execute(stmt)).mappings().first()
            return None if row is None else row_to_area(row)

        return await self._db.run(read)

    async def put(self, key: str, area: GeoArea) -> None:
        """Insert or replace the entry, stamped with the current time."""
        values = {**area_to_row(key, area), "fetched_at": self._clock.now()}
        stmt = pg_insert(GeocodeCacheRow).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["key"], set_={k: stmt.excluded[k] for k in values if k != "key"}
        )

        async def tx(conn: AsyncConnection) -> None:
            await conn.execute(stmt)

        await self._db.run(tx)
