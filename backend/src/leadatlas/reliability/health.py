"""Health summary builder (06 B6)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from leadatlas.domain import (
    CanaryMode,
    Clock,
    HealthRepo,
    LeadAtlasError,
    Settings,
    TaskQueue,
)
from leadatlas.reliability.canary_schedule import HISTORY
from leadatlas.reliability.health_models import (
    CanaryHealth,
    DatabaseHealth,
    HealthLevel,
    HealthSnapshot,
    ParserHealth,
    worst_level,
)
from leadatlas.reliability.health_rules import (
    PARSER_WINDOW,
    blocks_health,
    breakers_health,
    canary_mode_health,
    parser_health,
    queue_health,
    worker_health,
)

BLOCK_SCAN_LIMIT = 1000
"""Block events read to count the last 24 h; counts above this are reported as this value."""

type DbPing = Callable[[], Awaitable[None]]
"""Runs a trivial query; raises ``LeadAtlasError`` (normally ``StorageError``) when unreachable."""


@dataclass(frozen=True, slots=True)
class HealthService:
    """Builds ``HealthSnapshot`` from ``HealthRepo``, the queue and a database ping.

    Every component is computed on each call; nothing is cached.
    """

    health: HealthRepo
    queue: TaskQueue
    clock: Clock
    settings: Settings
    db_ping: DbPing
    worker_started_at: datetime | None = None
    """When the worker started, if known; bounds the canary "never completed" warning."""

    async def snapshot(self) -> HealthSnapshot:
        """Return every component and the overall status (worst component level)."""
        now = self.clock.now()
        database = await self.database()
        worker = worker_health(await self.health.last_worker_seen(), now)
        breakers = breakers_health(await self.health.list_breakers(), now)
        canary = await self.canary()
        parser = await self.parser()
        queue = queue_health(
            await self.queue.stats(),
            job_slots=self.settings.job_concurrency,
            aux_slots=self.settings.aux_task_concurrency,
        )
        blocks = blocks_health(await self.health.recent_block_events(BLOCK_SCAN_LIMIT), now)
        status = worst_level(
            database.level,
            worker.level,
            breakers.level,
            canary.level,
            parser.level,
            queue.level,
            blocks.level,
        )
        return HealthSnapshot(
            status=status,
            generated_at=now,
            database=database,
            worker=worker,
            breakers=breakers,
            canary=canary,
            parser=parser,
            queue=queue,
            blocks=blocks,
        )

    async def database(self) -> DatabaseHealth:
        """Ping the database; ``critical`` when it is unreachable."""
        started = self.clock.now()
        try:
            await self.db_ping()
        except LeadAtlasError as exc:
            return DatabaseHealth(
                level=HealthLevel.CRITICAL, reachable=False, error=type(exc).__name__
            )
        latency = (self.clock.now() - started) / timedelta(milliseconds=1)
        return DatabaseHealth(level=HealthLevel.OK, reachable=True, latency_ms=int(latency))

    async def canary(self) -> CanaryHealth:
        """Last run per mode and the B5.4 level; ``disabled`` when the canary is off."""
        if not self.settings.canary_enabled:
            return CanaryHealth(level=HealthLevel.DISABLED)
        now = self.clock.now()
        modes = tuple(
            [
                canary_mode_health(
                    mode,
                    await self.health.last_canary_runs(mode, HISTORY),
                    now,
                    self.settings,
                    self.worker_started_at,
                )
                for mode in CanaryMode
            ]
        )
        return CanaryHealth(level=worst_level(*(m.level for m in modes)), modes=modes)

    async def parser(self) -> ParserHealth:
        """Parser fill and fallback rates over the last 24 hours with their B5.4 level."""
        now = self.clock.now()
        samples = await self.health.drift_samples_since(now - PARSER_WINDOW)
        runs = [
            run for mode in CanaryMode for run in await self.health.last_canary_runs(mode, HISTORY)
        ]
        return parser_health(samples, runs, self.settings)
