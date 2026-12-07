"""The process container built by ``bootstrap.build_container`` (06 A9).

``Container`` holds every wired collaborator of one process and closes them in reverse order.
``MapsFactory`` is the seam through which the maps collectors (T2.1) are plugged in.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Protocol

import asyncpg  # type: ignore[import-untyped]  # asyncpg ships no type stubs
import structlog
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain import (
    BrowserLifecycle,
    Clock,
    CollectMode,
    DetailEnricher,
    Exporter,
    Geocoder,
    PlaceCollector,
    PlaceParser,
    ProxyPool,
    RateLimiter,
    Rng,
    Settings,
    StorageError,
)
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.maintenance import Maintenance
from leadatlas.jobs.proxies import RebuildableProxyPool
from leadatlas.jobs.queue_pg import PgTaskQueue
from leadatlas.jobs.runner import JobRunner
from leadatlas.jobs.service import JobService
from leadatlas.jobs.signals_pg import PgJobSignals
from leadatlas.jobs.tasks import TaskRegistry
from leadatlas.jobs.worker import Worker, make_worker_id
from leadatlas.reliability import CanaryRunner, HealthService
from leadatlas.storage import Database, Repositories
from leadatlas.storage.migrate import check_schema_current

type Role = Literal["worker", "api", "cli"]
type Closer = Callable[[], Awaitable[None]]
type Chore = Callable[[], Awaitable[object]]

WORKER_ALIVE_S = 120.0
"""The CLI treats a worker as alive when its heartbeat is younger than this (07-CR7)."""

_log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class MapsContext:
    """What the maps collectors are built from."""

    settings: Settings
    clock: Clock
    rng: Rng
    limiter: RateLimiter
    proxies: ProxyPool
    parser: PlaceParser


@dataclass(frozen=True, slots=True)
class MapsPorts:
    """The maps implementations the pipeline needs."""

    collectors: Mapping[CollectMode, PlaceCollector]
    detail: DetailEnricher
    browsers: Sequence[BrowserLifecycle] = ()
    aclose: Closer | None = None


class MapsFactory(Protocol):
    """Builds ``MapsPorts`` (implemented by T2.1's maps package)."""

    def __call__(self, context: MapsContext) -> MapsPorts:
        """Return the collectors for all three modes, the detail enricher and browsers."""


@dataclass(slots=True)
class Container:
    """Everything one process needs; ``aclose`` releases it.

    ``deps`` and ``runner`` exist for the ``worker`` and ``cli`` roles only, and so do the
    ``exporter`` and the ``canary`` runner that the CLI runtime is built from.
    """

    settings: Settings
    role: Role
    clock: Clock
    db: Database
    repos: Repositories
    queue: PgTaskQueue
    signals: PgJobSignals
    registry: TaskRegistry
    job_service: JobService
    health_service: HealthService
    geocoder: Geocoder
    started_at: datetime
    deps: Deps | None = None
    runner: JobRunner | None = None
    exporter: Exporter | None = None
    canary: CanaryRunner | None = None
    proxies: RebuildableProxyPool | None = None
    chores: list[tuple[str, Chore]] = field(default_factory=list)
    closers: list[Closer] = field(default_factory=list)

    async def check_schema(self) -> None:
        """``SchemaNotCurrentError`` unless the database is at the head migration.

        A database that cannot be reached raises ``StorageError`` instead: the driver's own
        connection error never leaves the process container.
        """
        try:
            await check_schema_current(self.db.engine)
        except (SQLAlchemyError, OSError) as exc:
            msg = "cannot read the schema revision"
            raise StorageError(msg) from exc

    async def worker_alive(self) -> bool:
        """Whether a worker wrote a heartbeat within the last 120 s (07-CR7)."""
        seen = await self.repos.health.last_worker_seen()
        return seen is not None and self.clock.now() - seen < timedelta(seconds=WORKER_ALIVE_S)

    def make_worker(self) -> Worker:
        """A ``Worker`` over this container's queue, registry and maintenance chores."""
        worker_id = make_worker_id(int(self.started_at.timestamp()))
        maintenance = Maintenance(
            jobs=self.repos.jobs,
            queue=self.queue,
            health=self.repos.health,
            clock=self.clock,
            settings=self.settings,
            worker_id=worker_id,
            chores=tuple(self.chores),
        )
        return Worker(self.queue, self.registry, self.clock, self.settings, worker_id, maintenance)

    async def aclose(self) -> None:
        """Close browsers, HTTP clients, the listener and the database, newest first.

        Every closer runs even when an earlier one raises, so one stuck browser cannot keep
        the database pool open; the first error is raised once all of them ran.
        """
        failed: list[BaseException] = []
        while self.closers:
            closer = self.closers.pop()
            try:
                await closer()
            except Exception as exc:  # boundary: the remaining resources must still be released
                _log.error("container.close_failed", closer=_name_of(closer), exc_info=True)
                failed.append(exc)
        if failed:
            raise failed[0]


def _name_of(closer: Closer) -> str:
    """A loggable name of a closer: ``Class.method`` for bound methods, else its qualname."""
    owner = getattr(closer, "__self__", None)
    name = getattr(closer, "__name__", "")
    return (
        f"{type(owner).__name__}.{name}"
        if owner is not None
        else getattr(closer, "__qualname__", name)
    )


def listener_factory(settings: Settings) -> Callable[[], Awaitable[asyncpg.Connection]]:
    """A dedicated ``asyncpg`` connection (outside the pool) for ``LISTEN``.

    It is bounded by ``db_connect_timeout_s`` like every other connection attempt.
    """
    url = settings.require_database_url().get_secret_value()
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    timeout_s = settings.db_connect_timeout_s

    async def connect() -> asyncpg.Connection:
        return await asyncpg.connect(dsn, timeout=timeout_s)

    return connect


def db_ping(db: Database) -> Callable[[], Awaitable[None]]:
    """``SELECT 1`` through the pool; raises ``StorageError`` when unreachable."""

    async def ping() -> None:
        async def fn(conn: AsyncConnection) -> None:
            await conn.execute(text("SELECT 1"))

        await db.run(fn)

    return ping
