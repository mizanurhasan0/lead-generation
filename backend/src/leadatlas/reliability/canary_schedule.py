"""Canary query, next-due computation and the scheduler (06 B5.1, B5.2)."""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

import structlog

from leadatlas.domain import (
    BBox,
    CanaryMode,
    CanaryOutcome,
    CanaryRun,
    Cell,
    CellId,
    CellQuery,
    Clock,
    HealthRepo,
    Rng,
    Settings,
    TaskQueue,
)

CANARY_CELL_ID = CellId("canary")
CANARY_HALF_SIDE_DEG = 0.01
"""The canary cell spans this many degrees either side of ``canary_center`` (06 B5.1)."""

CANARY_MAX_RESULTS = 20
CANARY_LANGUAGE = "en"
CANARY_COUNTRY = "US"

HISTORY = 20
"""Runs per mode read back to find the last completed ones."""

INTERVAL_JITTER = 0.1
"""Normal runs are spread by ±10 % of the interval (06 B5.2)."""

RETRY_DIVISOR = 4
"""Skipped, blocked and errored runs retry after a quarter of the interval (06 B5.2)."""

START_DELAY_S = (60.0, 600.0)
"""With no stored run, the first run waits a delay drawn once from this range (06 B5.2)."""

TASK_RUN_CANARY = "run_canary"
"""Queue task name of a canary run (``jobs.TASK_RUN_CANARY`` must use the same value)."""

INCOMPLETE = frozenset({CanaryOutcome.SKIPPED, CanaryOutcome.BLOCKED, CanaryOutcome.ERROR})
"""Outcomes that do not count as a completed run (06 B5.4)."""

_log = structlog.get_logger(__name__)


def canary_query(settings: Settings) -> CellQuery:
    """The fixed known-answer query: one depth-0 cell around ``canary_center``."""
    center = settings.canary_center
    bbox = BBox(
        min_lat=max(center.lat - CANARY_HALF_SIDE_DEG, -90.0),
        min_lng=max(center.lng - CANARY_HALF_SIDE_DEG, -180.0),
        max_lat=min(center.lat + CANARY_HALF_SIDE_DEG, 90.0),
        max_lng=min(center.lng + CANARY_HALF_SIDE_DEG, 180.0),
    )
    cell = Cell(id=CANARY_CELL_ID, bbox=bbox, center=center, zoom=settings.canary_zoom, depth=0)
    return CellQuery(
        keyword=settings.canary_keyword,
        cell=cell,
        language=CANARY_LANGUAGE,
        country_code=CANARY_COUNTRY,
        max_results=CANARY_MAX_RESULTS,
    )


def interval_s(settings: Settings, mode: CanaryMode) -> float:
    """The scheduling interval of ``mode``."""
    if mode is CanaryMode.FAST:
        return settings.canary_fast_interval_s
    return settings.canary_browser_interval_s


def completed(runs: Sequence[CanaryRun]) -> list[CanaryRun]:
    """The completed runs among ``runs`` (newest first in, newest first out)."""
    return [r for r in runs if r.outcome not in INCOMPLETE]


def next_due_at(  # noqa: PLR0913 - inputs of the B5.2 rule
    settings: Settings,
    rng: Rng,
    *,
    mode: CanaryMode,
    started_at: datetime,
    outcome: CanaryOutcome,
    previous: Sequence[CanaryRun],
) -> datetime:
    """When the next run of ``mode`` is due after a run with ``outcome`` (06 B5.2).

    ``previous`` are the earlier runs of the mode, newest first; a ``FAIL`` is confirmed when
    the last completed one also failed.
    """
    interval = interval_s(settings, mode)
    if outcome in INCOMPLETE:
        return started_at + timedelta(seconds=interval / RETRY_DIVISOR)
    if outcome is CanaryOutcome.FAIL:
        earlier = completed(previous)
        if not earlier or earlier[0].outcome is not CanaryOutcome.FAIL:
            return started_at + timedelta(seconds=settings.canary_confirm_delay_s)
    factor = 1.0 + rng.uniform(-INTERVAL_JITTER, INTERVAL_JITTER)
    return started_at + timedelta(seconds=interval * factor)


class CanaryScheduler:
    """Enqueues ``run_canary`` tasks when a mode is due; called by the maintenance loop.

    The schedule is read from the stored runs, so it survives restarts. With no stored run of
    a mode, the first one is due once the worker has been up for a start delay drawn once
    from 60..600 s.
    """

    def __init__(
        self,
        health: HealthRepo,
        queue: TaskQueue,
        clock: Clock,
        rng: Rng,
        settings: Settings,
    ) -> None:
        self._health = health
        self._queue = queue
        self._settings = settings
        self._started_at = clock.now()
        self._start_delay = timedelta(seconds=rng.uniform(*START_DELAY_S))

    @property
    def first_due_at(self) -> datetime:
        """When a mode without stored runs first becomes due."""
        return self._started_at + self._start_delay

    async def due(self, now: datetime) -> tuple[CanaryMode, ...]:
        """Enqueue a run for every due mode and return those modes."""
        if not self._settings.canary_enabled:
            return ()
        enqueued: list[CanaryMode] = []
        for mode in CanaryMode:
            last = await self._health.last_canary_runs(mode, 1)
            due_at = last[0].next_due_at if last else self.first_due_at
            if now < due_at:
                continue
            payload: Mapping[str, str] = {"mode": mode.value}
            await self._queue.enqueue(
                TASK_RUN_CANARY, payload, dedup_key=f"{TASK_RUN_CANARY}:{mode.value}"
            )
            _log.info("canary.enqueued", mode=mode)
            enqueued.append(mode)
        return tuple(enqueued)
