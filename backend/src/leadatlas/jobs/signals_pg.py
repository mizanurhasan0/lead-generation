"""``PgJobSignals``: job signals over PostgreSQL ``NOTIFY`` / ``LISTEN`` (06 A8, D4).

``publish`` runs ``pg_notify`` through the pool. ``subscribe`` shares one dedicated listener
connection (outside the pool) per process and fans out to one bounded queue per subscriber.
On overflow the oldest entries are dropped and the subscriber receives a resync signal
(``status`` with ``{"resync": true}``), so it re-reads the job row. The listener reconnects with
backoff 1, 2, 4, ... 30 s.
"""

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any, Protocol

import structlog
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain import Clock, JobId, JobSignal, JobSignalType
from leadatlas.storage import Database

CHANNEL = "leadatlas_job"
MAX_PAYLOAD_BYTES = 512
SUBSCRIBER_QUEUE = 64
RECONNECT_MAX_S = 30.0

_log = structlog.get_logger(__name__)


class Listener(Protocol):
    """The slice of an ``asyncpg.Connection`` the listener uses."""

    async def add_listener(self, channel: str, callback: Callable[..., object]) -> None:
        """Subscribe ``callback(connection, pid, channel, payload)`` to ``channel``."""

    async def close(self) -> None:
        """Close the connection."""

    def is_closed(self) -> bool:
        """Whether the connection is closed."""


type Connect = Callable[[], Awaitable[Listener]]


def encode(signal: JobSignal) -> str:
    """The NOTIFY payload ``{"j", "t", "d"}``; ``d`` is dropped when it would exceed 512 bytes."""
    dumped = signal.model_dump(mode="json")
    body = {"j": dumped["job_id"], "t": dumped["type"], "d": dumped["data"]}
    raw = json.dumps(body, separators=(",", ":"))
    if len(raw.encode()) > MAX_PAYLOAD_BYTES:
        raw = json.dumps({"j": body["j"], "t": body["t"], "d": {}}, separators=(",", ":"))
    return raw


def decode(raw: str) -> JobSignal | None:
    """Parse a NOTIFY payload; ``None`` when it is not one of ours."""
    try:
        body = json.loads(raw)
        return JobSignal(job_id=body["j"], type=JobSignalType(body["t"]), data=body.get("d", {}))
    except (ValueError, KeyError, TypeError, ValidationError):
        return None


def resync(job_id: JobId) -> JobSignal:
    """The signal a subscriber gets after its queue overflowed."""
    return JobSignal(job_id=job_id, type=JobSignalType.STATUS, data={"resync": True})


class PgJobSignals:
    """``JobSignals`` port over PostgreSQL."""

    def __init__(self, db: Database, clock: Clock, connect: Connect | None = None) -> None:
        self._db = db
        self._clock = clock
        self._connect = connect
        self._queues: dict[JobId, list[asyncio.Queue[JobSignal]]] = {}
        self._listener: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()

    async def publish(self, signal: JobSignal) -> None:
        """``SELECT pg_notify('leadatlas_job', <json>)``."""
        payload = encode(signal)

        async def fn(conn: AsyncConnection) -> None:
            await conn.execute(text("SELECT pg_notify(:c, :p)"), {"c": CHANNEL, "p": payload})

        await self._db.run(fn)

    async def subscribe(self, job_id: JobId) -> AsyncGenerator[JobSignal]:
        """Yield signals of ``job_id`` published after the listener is up."""
        queue: asyncio.Queue[JobSignal] = asyncio.Queue(SUBSCRIBER_QUEUE)
        self._queues.setdefault(job_id, []).append(queue)
        self._ensure_listener()
        try:
            while True:
                yield await queue.get()
        finally:
            subscribers = self._queues.get(job_id, [])
            if queue in subscribers:
                subscribers.remove(queue)
            if not subscribers:
                self._queues.pop(job_id, None)

    async def wait_listening(self) -> None:
        """Return once the listener connection is subscribed (for tests and the API start)."""
        self._ensure_listener()
        await self._ready.wait()

    async def aclose(self) -> None:
        """Stop the listener task."""
        task, self._listener = self._listener, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _ensure_listener(self) -> None:
        if self._connect is None:
            msg = "PgJobSignals.subscribe needs a listener connection factory"
            raise RuntimeError(msg)
        if self._listener is None or self._listener.done():
            self._listener = asyncio.ensure_future(self._listen())

    async def _listen(self) -> None:
        delay = 1.0
        while True:
            conn: Listener | None = None
            try:
                if self._connect is None:  # pragma: no cover - checked by _ensure_listener
                    return
                conn = await self._connect()
                await conn.add_listener(CHANNEL, self._on_notify)
                self._ready.set()
                delay = 1.0
                while not conn.is_closed():
                    await self._clock.sleep(1.0)
            except Exception:  # boundary: reconnect with backoff (06 A8)
                _log.warning("signals.listener_down", exc_info=True)
            finally:
                self._ready.clear()
                if conn is not None and not conn.is_closed():
                    await conn.close()
            await self._clock.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_S)

    def _on_notify(self, *args: Any) -> None:
        raw = args[-1]
        signal = decode(raw) if isinstance(raw, str) else None
        if signal is None:
            return
        for queue in self._queues.get(signal.job_id, []):
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(resync(signal.job_id))
            queue.put_nowait(signal)
