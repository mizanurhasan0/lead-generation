"""``PgHealthRepo``: breakers, canary runs, drift samples, block events, heartbeats (06 CR-10)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, func, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain.enums import CanaryMode
from leadatlas.domain.models import BlockEvent, BreakerRecord, CanaryRun, DriftSample
from leadatlas.domain.ports import Clock
from leadatlas.storage.db import Database
from leadatlas.storage.mappers.text import TEXT_MAX, opt_text
from leadatlas.storage.tables import (
    BlockEventRow,
    BreakerStateRow,
    CanaryRunRow,
    ParserDriftRow,
    WorkerHeartbeatRow,
)

_BREAKER_FIELDS = tuple(BreakerRecord.model_fields)


def _json(model: Any) -> dict[str, Any]:
    """Model fields as column values: enums as their text, datetimes and UUIDs kept."""
    data: dict[str, Any] = model.model_dump(mode="python")
    return {k: str(v) if isinstance(v, StrEnum) else v for k, v in data.items()}


def _row(row: Mapping[Any, Any], names: Sequence[str]) -> dict[str, Any]:
    return {name: row[name] for name in names}


class PgHealthRepo:
    """``HealthRepo`` on PostgreSQL."""

    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def _exec(self, stmt: Any) -> int:
        async def tx(conn: AsyncConnection) -> int:
            return int((await conn.execute(stmt)).rowcount)

        return await self._db.run(tx)

    async def _all(self, stmt: Any) -> list[dict[str, Any]]:
        async def read(conn: AsyncConnection) -> list[dict[str, Any]]:
            return [dict(r) for r in (await conn.execute(stmt)).mappings()]

        return await self._db.run(read)

    async def load_breaker(self, target: str) -> BreakerRecord | None:
        """The stored record of ``target``."""
        rows = await self._all(
            select(BreakerStateRow.__table__).where(BreakerStateRow.target == target)
        )
        return BreakerRecord.model_validate(_row(rows[0], _BREAKER_FIELDS)) if rows else None

    async def save_breaker(self, record: BreakerRecord) -> None:
        """Insert or replace the record of ``record.target``."""
        values = _json(record)
        stmt = pg_insert(BreakerStateRow).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["target"], set_={k: stmt.excluded[k] for k in values if k != "target"}
        )
        await self._exec(stmt)

    async def list_breakers(self) -> Sequence[BreakerRecord]:
        """Every record, by target."""
        rows = await self._all(select(BreakerStateRow.__table__).order_by(BreakerStateRow.target))
        return [BreakerRecord.model_validate(_row(r, _BREAKER_FIELDS)) for r in rows]

    async def delete_breakers_idle_since(self, before: datetime) -> int:
        """Delete records idle since ``before``: ``greatest(updated_at, open_until) < before``.

        An ``OPEN`` record whose cooldown is still running survives (lead decision, 06 B3.4).
        """
        last_active = func.greatest(BreakerStateRow.updated_at, BreakerStateRow.open_until)
        return await self._exec(delete(BreakerStateRow).where(last_active < before))

    async def add_canary_run(self, run: CanaryRun) -> None:
        """Store one run."""
        values = run.model_dump(mode="json")
        values.update(
            id=run.id,
            started_at=run.started_at,
            finished_at=run.finished_at,
            next_due_at=run.next_due_at,
            reasons=[opt_text(r, TEXT_MAX) or "" for r in run.reasons],
        )
        await self._exec(insert(CanaryRunRow).values(**values))

    async def last_canary_runs(self, mode: CanaryMode, limit: int) -> Sequence[CanaryRun]:
        """The newest ``limit`` runs of ``mode``, newest first."""
        stmt = (
            select(CanaryRunRow.__table__)
            .where(CanaryRunRow.mode == str(mode))
            .order_by(CanaryRunRow.started_at.desc(), CanaryRunRow.id.desc())
            .limit(limit)
        )
        return [CanaryRun.model_validate(r) for r in await self._all(stmt)]

    async def add_drift_sample(self, sample: DriftSample) -> None:
        """Store one sample."""
        values = sample.model_dump(mode="json")
        values.update(id=sample.id, recorded_at=sample.recorded_at)
        await self._exec(insert(ParserDriftRow).values(**values))

    async def drift_samples_since(self, since: datetime) -> Sequence[DriftSample]:
        """Samples recorded at or after ``since``, oldest first."""
        stmt = (
            select(ParserDriftRow.__table__)
            .where(ParserDriftRow.recorded_at >= since)
            .order_by(ParserDriftRow.recorded_at, ParserDriftRow.id)
        )
        return [DriftSample.model_validate(r) for r in await self._all(stmt)]

    async def add_block_event(self, event: BlockEvent) -> None:
        """Store one block event."""
        values = _json(event)
        values["detail"] = opt_text(event.detail)
        await self._exec(insert(BlockEventRow).values(**values))

    async def recent_block_events(self, limit: int) -> Sequence[BlockEvent]:
        """The newest ``limit`` events, newest first."""
        stmt = (
            select(BlockEventRow.__table__)
            .order_by(BlockEventRow.observed_at.desc(), BlockEventRow.id.desc())
            .limit(limit)
        )
        names = tuple(BlockEvent.model_fields)
        return [BlockEvent.model_validate(_row(r, names)) for r in await self._all(stmt)]

    async def touch_worker(self, worker_id: str, at: datetime) -> None:
        """Record a heartbeat; ``started_at`` keeps the first one."""
        stmt = pg_insert(WorkerHeartbeatRow).values(
            worker_id=worker_id, started_at=at, last_seen_at=at
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["worker_id"],
            set_={
                "last_seen_at": func.greatest(
                    WorkerHeartbeatRow.last_seen_at, stmt.excluded.last_seen_at
                )
            },
        )
        await self._exec(stmt)

    async def last_worker_seen(self) -> datetime | None:
        """The newest heartbeat of any worker."""

        async def read(conn: AsyncConnection) -> datetime | None:
            stmt = select(func.max(WorkerHeartbeatRow.last_seen_at))
            value: datetime | None = (await conn.execute(stmt)).scalar_one()
            return value

        return await self._db.run(read)
