"""``PgTaskQueue``: the in-house PostgreSQL task queue (06 A7.4) on the ``task_queue`` table.

The table and its partial unique indexes belong to ``storage`` (migration ``0001``). Every
method is one ``Database.run`` transaction; timestamps come from the injected ``Clock``, never
from ``now()`` in SQL. Claims use ``FOR UPDATE SKIP LOCKED``.
"""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import RowMapping, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain import Clock, JsonValue, QueueError, QueueStats, StorageError
from leadatlas.jobs import queue_sql as sql
from leadatlas.jobs.queue import (
    DEAD_RETENTION_S,
    DEFAULT_MAX_ATTEMPTS,
    ClaimedTask,
    DeadLetterHook,
    backoff_s,
    stored_error,
)
from leadatlas.storage import Database

CLAIM_ROUNDS = 10
"""Dead rows skipped per ``claim`` call before giving up for this poll."""

_log = structlog.get_logger(__name__)

type Row = RowMapping


def _task(row: Row) -> ClaimedTask:
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return ClaimedTask(
        id=int(row["id"]),
        task=str(row["task"]),
        payload=payload,
        attempt=int(row["attempts"]),
        dedup_key=row["dedup_key"],
        max_attempts=int(row["max_attempts"]),
    )


class PgTaskQueue:
    """``TaskQueue`` and ``QueueBackend`` over PostgreSQL."""

    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        visibility_timeout_s: float,
        max_attempts: Callable[[str], int] | None = None,
    ) -> None:
        self._db = db
        self._clock = clock
        self._lease = timedelta(seconds=visibility_timeout_s)
        self._max_attempts = max_attempts or (lambda _task: DEFAULT_MAX_ATTEMPTS)
        self.dead_letter: DeadLetterHook | None = None

    async def _run[T](self, fn: Callable[[AsyncConnection], Awaitable[T]]) -> T:
        try:
            return await self._db.run(fn)
        except StorageError as exc:
            msg = f"task queue: {exc}"
            raise QueueError(msg) from exc

    async def enqueue(
        self,
        task: str,
        payload: Mapping[str, JsonValue],
        *,
        dedup_key: str | None = None,
        delay_s: float | None = None,
    ) -> None:
        """Insert a ``ready`` row; a waiting row with the same key makes this a no-op."""
        now = self._clock.now()
        params = {
            "task": task,
            "payload": json.dumps(payload),
            "dedup_key": dedup_key,
            "max_attempts": self._max_attempts(task),
            "run_at": now + timedelta(seconds=max(delay_s or 0.0, 0.0)),
            "now": now,
        }

        async def fn(conn: AsyncConnection) -> None:
            await conn.execute(text(sql.ENQUEUE), params)

        await self._run(fn)

    async def claim(self, tasks: Sequence[str], worker_id: str) -> ClaimedTask | None:
        """Lease the oldest runnable task; rows past ``max_attempts`` go ``dead`` first."""
        for _ in range(CLAIM_ROUNDS):
            claimed = await self._claim_once(tasks, worker_id)
            if claimed is None:
                return None
            if claimed.attempt <= claimed.max_attempts:
                return claimed
            await self._mark_dead(claimed, worker_id, "attempts exhausted")
        return None

    async def _claim_once(self, tasks: Sequence[str], worker_id: str) -> ClaimedTask | None:
        now = self._clock.now()
        stmt = text(sql.CLAIM).bindparams(bindparam("tasks", type_=ARRAY(Text())))
        params = {"tasks": list(tasks), "now": now, "until": now + self._lease, "w": worker_id}

        async def fn(conn: AsyncConnection) -> ClaimedTask | None:
            try:
                async with conn.begin_nested():
                    row = (await conn.execute(stmt, params)).mappings().first()
            except IntegrityError:
                return None  # a concurrent claim of the same dedup key won
            return None if row is None else _task(row)

        return await self._run(fn)

    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool:
        """Extend the lease of ``attempt`` while this worker still holds it."""
        now = self._clock.now()
        params = {
            "id": task_id,
            "w": worker_id,
            "attempt": attempt,
            "until": now + self._lease,
            "now": now,
        }

        async def fn(conn: AsyncConnection) -> bool:
            return (await conn.execute(text(sql.HEARTBEAT), params)).first() is not None

        return await self._run(fn)

    async def complete(self, task_id: int, worker_id: str, *, attempt: int) -> None:
        """Mark the task ``done`` while ``worker_id`` holds the lease of ``attempt``."""
        params = {"id": task_id, "w": worker_id, "attempt": attempt, "now": self._clock.now()}

        async def fn(conn: AsyncConnection) -> None:
            await conn.execute(text(sql.COMPLETE), params)

        await self._run(fn)

    async def fail(
        self, task_id: int, worker_id: str, error: str, *, attempt: int, retry: bool = True
    ) -> None:
        """Back to ``ready`` after ``min(600, 30 * 2^(attempts-1))`` s, or ``dead``."""
        now = self._clock.now()
        last_error = stored_error(error)

        async def fn(conn: AsyncConnection) -> ClaimedTask | None:
            owned = {"id": task_id, "w": worker_id, "attempt": attempt}
            row = (await conn.execute(text(sql.LOCK_ROW), owned)).mappings().first()
            if row is None:
                _log.warning("task.not_owner", task_id=task_id, op="fail")
                return None
            task = _task(row)
            if not retry or task.attempt >= task.max_attempts:
                dead = {**owned, "now": now, "err": last_error}
                await conn.execute(text(sql.DEAD), dead)
                return task
            run_at = now + timedelta(seconds=backoff_s(task.attempt))
            params = {**owned, "now": now, "run_at": run_at, "err": last_error}
            await _to_ready(conn, sql.RETRY, params)
            return None

        dead = await self._run(fn)
        if dead is not None:
            await self._dead_hook(dead)

    async def release(self, task_id: int, worker_id: str, *, attempt: int) -> None:
        """Back to ``ready`` now with the attempt given back; ``done`` if a duplicate waits."""
        params = {"id": task_id, "w": worker_id, "attempt": attempt, "now": self._clock.now()}

        async def fn(conn: AsyncConnection) -> None:
            await _to_ready(conn, sql.RELEASE, params)

        await self._run(fn)

    async def release_orphans(self, worker_id: str) -> int:
        """Every running row not leased by ``worker_id`` back to ``ready`` (crash counted)."""
        now = self._clock.now()

        async def fn(conn: AsyncConnection) -> int:
            rows = (await conn.execute(text(sql.ORPHANS), {"w": worker_id})).all()
            for task_id, owner, attempts in rows:
                params = {"id": task_id, "w": owner, "attempt": attempts, "now": now}
                await _to_ready(conn, sql.ORPHAN_READY, params)
            return len(rows)

        return await self._run(fn)

    async def has_live(self, dedup_key: str) -> bool:
        """A row with this key is ``ready``, or ``running`` with a lease that has not expired."""
        params = {"key": dedup_key, "now": self._clock.now()}

        async def fn(conn: AsyncConnection) -> bool:
            return (await conn.execute(text(sql.HAS_LIVE), params)).first() is not None

        return await self._run(fn)

    async def stats(self) -> QueueStats:
        """Ready and running counts per task, oldest ready age, dead rows of the last 24 h."""
        now = self._clock.now()
        params = {"now": now, "since": now - timedelta(days=1)}

        async def fn(conn: AsyncConnection) -> QueueStats:
            counts = (await conn.execute(text(sql.STATS_COUNTS))).all()
            ready = {str(t): int(n) for status, t, n in counts if status == "ready"}
            running = {str(t): int(n) for status, t, n in counts if status == "running"}
            oldest = (await conn.execute(text(sql.STATS_OLDEST), params)).scalar()
            dead = (await conn.execute(text(sql.STATS_DEAD), params)).scalar()
            age = None if oldest is None else max((now - oldest).total_seconds(), 0.0)
            return QueueStats(
                ready=ready, running=running, oldest_ready_age_s=age, dead_24h=int(dead or 0)
            )

        return await self._run(fn)

    async def purge_done(self, older_than: datetime) -> int:
        """Delete old ``done`` rows and ``dead`` rows older than 30 days."""
        dead_before = self._clock.now() - timedelta(seconds=DEAD_RETENTION_S)
        params = {"before": older_than, "dead_before": dead_before}

        async def fn(conn: AsyncConnection) -> int:
            return (await conn.execute(text(sql.PURGE), params)).rowcount

        return await self._run(fn)

    async def _mark_dead(self, task: ClaimedTask, worker_id: str, error: str) -> None:
        params = {
            "id": task.id,
            "w": worker_id,
            "attempt": task.attempt,
            "now": self._clock.now(),
            "err": error,
        }

        async def fn(conn: AsyncConnection) -> None:
            await conn.execute(text(sql.DEAD), params)

        await self._run(fn)
        await self._dead_hook(task)

    async def _dead_hook(self, task: ClaimedTask) -> None:
        _log.error("task.dead", task_id=task.id, task=task.task, attempt=task.attempt)
        if self.dead_letter is not None:
            await self.dead_letter(task)


async def _to_ready(conn: AsyncConnection, statement: str, params: Mapping[str, Any]) -> None:
    """Run a move to ``ready``; when a duplicate already waits, the row is ``done`` instead."""
    try:
        async with conn.begin_nested():
            await conn.execute(text(statement), params)
    except IntegrityError:
        await conn.execute(text(sql.DONE_DUPLICATE), params)
