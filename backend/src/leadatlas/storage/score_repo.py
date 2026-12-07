"""``PgScoreRepo`` and ``PgScoreProfileRepo`` (05-storage.md 7; 03-CCR-7)."""

from collections.abc import Sequence

from sqlalchemy import Text, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.errors import NotFound
from leadatlas.domain.ids import BusinessId
from leadatlas.domain.models import LeadScore, ScoreProfile
from leadatlas.domain.ports import Clock
from leadatlas.storage.db import Database
from leadatlas.storage.mappers.lead import score_to_parts
from leadatlas.storage.tables import AppSettingRow, LeadScoreRow

PROFILES_KEY = "scoring.profiles"


class PgScoreRepo:
    """``ScoreRepo``: the latest score per (business, profile)."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def save_many(self, items: Sequence[tuple[BusinessId, LeadScore]]) -> None:
        """Upsert every score; an unknown business raises ``NotFound``."""
        if not items:
            return
        now = self._clock.now()
        latest = {(b, s.profile): s for b, s in items}  # one row per key in a single INSERT
        rows = [
            {
                "business_id": business_id,
                "profile": profile,
                "total": score.total,
                "parts": score_to_parts(score),
                "scored_at": now,
            }
            for (business_id, profile), score in latest.items()
        ]
        stmt = pg_insert(LeadScoreRow).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["business_id", "profile"],
            set_={name: stmt.excluded[name] for name in ("total", "parts", "scored_at")},
        )

        async def tx(conn: AsyncConnection) -> None:
            await conn.execute(stmt)

        await self._db.run(tx)


class PgScoreProfileRepo:
    """``ScoreProfileRepo`` stored as one JSON object in ``app_setting`` (``scoring.profiles``)."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def list(self) -> Sequence[ScoreProfile]:
        """Every custom profile, by name."""

        async def read(conn: AsyncConnection) -> list[ScoreProfile]:
            stmt = select(AppSettingRow.value).where(AppSettingRow.key == PROFILES_KEY)
            value = (await conn.execute(stmt)).scalar_one_or_none() or {}
            return [ScoreProfile.model_validate(value[name]) for name in sorted(value)]

        return await self._db.run(read)

    async def save(self, profile: ScoreProfile) -> None:
        """Insert or replace ``profile`` atomically (jsonb concatenation)."""
        entry = {profile.name: profile.model_dump(mode="json")}
        stmt = pg_insert(AppSettingRow).values(
            key=PROFILES_KEY, value=entry, updated_at=self._clock.now()
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["key"],
            set_={
                "value": AppSettingRow.value.op("||")(stmt.excluded.value),
                "updated_at": stmt.excluded.updated_at,
            },
        )

        async def tx(conn: AsyncConnection) -> None:
            await conn.execute(stmt)

        await self._db.run(tx)

    async def delete(self, name: str) -> None:
        """Delete the profile ``name``; ``NotFound`` when there is none."""
        stmt = (
            update(AppSettingRow)
            .where(AppSettingRow.key == PROFILES_KEY, AppSettingRow.value.has_key(name))
            .values(
                value=AppSettingRow.value.op("-")(literal(name, Text())),
                updated_at=self._clock.now(),
            )
        )

        async def tx(conn: AsyncConnection) -> int:
            return int((await conn.execute(stmt)).rowcount)

        if await self._db.run(tx) == 0:
            msg = f"no score profile {name!r}"
            raise NotFound(msg)
