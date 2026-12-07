"""Pure level rules of the health summary (06 B5.4, B6)."""

from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta

from leadatlas.domain import (
    TARGET_GOOGLE_DETAIL,
    TARGET_GOOGLE_SEARCH,
    TARGET_NOMINATIM,
    BlockEvent,
    BreakerRecord,
    BreakerState,
    CanaryMode,
    CanaryOutcome,
    CanaryRun,
    DriftSample,
    QueueStats,
    Settings,
)
from leadatlas.reliability.breaker_policy import GOOGLE_TARGETS
from leadatlas.reliability.canary_rules import ratio
from leadatlas.reliability.canary_schedule import completed, interval_s
from leadatlas.reliability.drift import TRIP_WIRE_FIELDS
from leadatlas.reliability.health_models import (
    BlocksHealth,
    BreakersHealth,
    BreakerView,
    CanaryModeHealth,
    HealthLevel,
    ParserHealth,
    QueueHealth,
    WorkerHealth,
)

ALWAYS_LISTED = (TARGET_GOOGLE_SEARCH, TARGET_GOOGLE_DETAIL, TARGET_NOMINATIM)
RECENT_SITES = 20
RECENT_BLOCKS = 20
STALE_CANARY_INTERVALS = 3
"""No completed canary run for this many intervals is a warning (06 B5.4)."""

CONFIRMING_FAILS = 2
"""Two consecutive completed ``FAIL`` runs of a mode are critical (06 B5.4)."""

PARSER_WINDOW = timedelta(hours=24)
PARSER_MIN_PLACES = 40
"""Rate-based parser levels need at least this many places in the window (06 B5.4)."""

WORKER_STALE_S = 120.0
"""A heartbeat older than this means jobs will not run (06 B6)."""

JOB_TASK = "run_job"
"""Queue task name of a job run (``jobs.TASK_RUN_JOB`` must use the same value)."""

QUEUE_STALE_READY_S = 300.0
"""A ready task waiting longer than this while a slot is free is a warning (06 B6)."""


def _never_completed_too_long(
    runs: Sequence[CanaryRun], since: datetime | None, now: datetime, stale_after: timedelta
) -> bool:
    # Without a completed run, the 3 x interval window starts at the oldest known run or at
    # worker start, whichever is earlier; with neither there is nothing to measure from yet.
    starts = [r.started_at for r in runs]
    if since is not None:
        starts.append(since)
    return bool(starts) and now - min(starts) > stale_after


def canary_mode_health(
    mode: CanaryMode,
    runs: Sequence[CanaryRun],
    now: datetime,
    settings: Settings,
    since: datetime | None = None,
) -> CanaryModeHealth:
    """Level of one canary mode from its runs, newest first (06 B5.4).

    ``since`` is when the worker started, if known; it bounds the "no completed run for
    3 x interval" rule when no completed run exists.
    """
    stale_after = timedelta(seconds=interval_s(settings, mode) * STALE_CANARY_INTERVALS)
    if not runs:
        level = HealthLevel.OK
        if _never_completed_too_long(runs, since, now, stale_after):
            level = HealthLevel.WARN
        return CanaryModeHealth(mode=mode, level=level, reasons=("never_run",))
    last = runs[0]
    done = completed(runs)
    level = HealthLevel.OK
    if done and (
        done[0].format_changed
        or (
            len(done) >= CONFIRMING_FAILS
            and all(r.outcome is CanaryOutcome.FAIL for r in done[:CONFIRMING_FAILS])
        )
    ):
        level = HealthLevel.CRITICAL
    elif (
        (not done and _never_completed_too_long(runs, since, now, stale_after))
        or (done and done[0].outcome in {CanaryOutcome.WARN, CanaryOutcome.FAIL})
        or last.outcome in {CanaryOutcome.BLOCKED, CanaryOutcome.ERROR}
        or (done and now - done[0].started_at > stale_after)
    ):
        level = HealthLevel.WARN
    return CanaryModeHealth(
        mode=mode,
        level=level,
        outcome=last.outcome,
        started_at=last.started_at,
        age_s=max((now - last.started_at).total_seconds(), 0.0),
        reasons=last.reasons,
        next_due_at=last.next_due_at,
    )


def parser_health(
    samples: Sequence[DriftSample], canary_runs: Sequence[CanaryRun], settings: Settings
) -> ParserHealth:
    """Level of the parser over the drift samples of the last 24 hours (06 B5.4)."""
    places = sum(s.places for s in samples)
    fill: Counter[str] = Counter()
    fallback: Counter[str] = Counter()
    for sample in samples:
        fill.update(sample.fill)
        fallback.update(sample.fallback_hits)
    fill_rates = {name: ratio(n, places) for name, n in fill.items()}
    fallback_ratios = {name: ratio(n, places) for name, n in fallback.items()}
    changed = [s.recorded_at for s in samples if s.format_changed]
    last_changed = max(changed, default=None)
    reasons: list[str] = []
    critical = False
    if last_changed is not None and not any(
        r.outcome is CanaryOutcome.PASS and r.started_at > last_changed for r in canary_runs
    ):
        critical = True
        reasons.append("format_changed")
    warn = False
    if places >= PARSER_MIN_PLACES:
        for name in TRIP_WIRE_FIELDS:
            if fill_rates.get(name, 0.0) < settings.drift_trip_min_fill:
                critical = True
                reasons.append(f"tripwire:{name}")
        for name, minimum in settings.canary_min_fill.critical.items():
            if fill_rates.get(name, 0.0) < minimum:
                warn = True
                reasons.append(f"fill:{name}")
        for name, value in sorted(fallback_ratios.items()):
            if value > settings.canary_max_fallback_ratio:
                warn = True
                reasons.append(f"fallback:{name}")
    level = HealthLevel.CRITICAL if critical else HealthLevel.WARN if warn else HealthLevel.OK
    return ParserHealth(
        level=level,
        places=places,
        fill_rates=fill_rates,
        fallback_ratios=fallback_ratios,
        last_format_changed_at=last_changed,
        reasons=tuple(reasons),
    )


def breaker_view(record: BreakerRecord, now: datetime) -> BreakerView:
    """Health view of one stored breaker record."""
    retry: float | None = None
    if record.state is BreakerState.OPEN and record.open_until is not None:
        retry = max((record.open_until - now).total_seconds(), 0.0)
    return BreakerView(
        target=record.target,
        state=record.state,
        last_cause=record.last_cause,
        retry_after_s=retry,
        multiplier=record.multiplier,
        opened_at=record.opened_at,
    )


def breakers_health(records: Sequence[BreakerRecord], now: datetime) -> BreakersHealth:
    """Fixed targets always listed (``CLOSED`` without a row), ``site:*`` summarised (06 B6)."""
    by_target = {r.target: r for r in records}
    fixed = tuple(
        breaker_view(by_target[t], now)
        if t in by_target
        else BreakerView(target=t, state=BreakerState.CLOSED)
        for t in ALWAYS_LISTED
    )
    sites = sorted(
        (r for r in records if r.target not in ALWAYS_LISTED),
        key=lambda r: r.updated_at,
        reverse=True,
    )
    tripped = any(v.target in GOOGLE_TARGETS and v.state is not BreakerState.CLOSED for v in fixed)
    return BreakersHealth(
        level=HealthLevel.WARN if tripped else HealthLevel.OK,
        targets=fixed,
        sites_open=sum(1 for r in sites if r.state is BreakerState.OPEN),
        sites_recent=tuple(breaker_view(r, now) for r in sites[:RECENT_SITES]),
    )


def worker_health(last_seen: datetime | None, now: datetime) -> WorkerHealth:
    """``critical`` without a heartbeat or with one older than 120 s."""
    if last_seen is None:
        return WorkerHealth(level=HealthLevel.CRITICAL)
    age = max((now - last_seen).total_seconds(), 0.0)
    level = HealthLevel.CRITICAL if age > WORKER_STALE_S else HealthLevel.OK
    return WorkerHealth(level=level, last_seen_at=last_seen, age_s=age)


def _pool_waits_with_free_slot(counts_ready: int, counts_running: int, capacity: int) -> bool:
    return counts_ready > 0 and counts_running < capacity


def queue_health(stats: QueueStats, *, job_slots: int, aux_slots: int) -> QueueHealth:
    """``warn`` on a stale ready task while its pool has a free slot, or on any dead task in
    24 h. ``run_job`` uses the job pool (``job_concurrency``), every other task the aux pool
    (``aux_task_concurrency``), as in 06 A7.5.

    ``QueueStats`` reports the age of the oldest ready task, not its name, so a stale queue
    warns when any pool that has ready tasks also has a free slot.
    """
    job_ready = stats.ready.get(JOB_TASK, 0)
    job_running = stats.running.get(JOB_TASK, 0)
    aux_ready = sum(stats.ready.values()) - job_ready
    aux_running = sum(stats.running.values()) - job_running
    free = _pool_waits_with_free_slot(
        job_ready, job_running, job_slots
    ) or _pool_waits_with_free_slot(aux_ready, aux_running, aux_slots)
    stale = stats.oldest_ready_age_s is not None and stats.oldest_ready_age_s > QUEUE_STALE_READY_S
    warn = (stale and free) or stats.dead_24h > 0
    return QueueHealth(level=HealthLevel.WARN if warn else HealthLevel.OK, stats=stats)


def blocks_health(events: Sequence[BlockEvent], now: datetime) -> BlocksHealth:
    """Last 20 events, counts for 1 h and 24 h; ``warn`` if any in the last hour."""
    newest = sorted(events, key=lambda e: e.observed_at, reverse=True)
    last_1h = sum(1 for e in newest if now - e.observed_at <= timedelta(hours=1))
    last_24h = sum(1 for e in newest if now - e.observed_at <= PARSER_WINDOW)
    return BlocksHealth(
        level=HealthLevel.WARN if last_1h else HealthLevel.OK,
        recent=tuple(newest[:RECENT_BLOCKS]),
        last_1h=last_1h,
        last_24h=last_24h,
    )
