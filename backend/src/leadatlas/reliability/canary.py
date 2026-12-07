"""Canary runner: one known-answer search through the real collector ports (06 B5.1, B5.2).

The canary only alerts (06 D6). It never retries, never waits on a breaker, and never runs
while a job is running.
"""

from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

import structlog

from leadatlas.domain import (
    TARGET_GOOGLE_DETAIL,
    TARGET_GOOGLE_SEARCH,
    BlockEvent,
    BlockSignal,
    CanaryMode,
    CanaryOutcome,
    CanaryRun,
    CircuitBreaker,
    Clock,
    CollectMode,
    CollectResult,
    DetailEnricher,
    DriftSample,
    DriftSource,
    FormatChanged,
    HealthRepo,
    Job,
    JobStatus,
    PlaceCollector,
    RateLimiter,
    Rng,
    Settings,
)
from leadatlas.reliability.breaker_policy import cause_from_block
from leadatlas.reliability.canary_rules import (
    CanaryThresholds,
    CanaryVerdict,
    evaluate,
    fill_counts,
    worst,
)
from leadatlas.reliability.canary_schedule import HISTORY, canary_query, next_due_at
from leadatlas.reliability.clock import IdFactory
from leadatlas.reliability.timeout import run_with_timeout

CALL_TIMEOUT_S = 60.0
"""Upper bound on one canary request (06 B5.1)."""

MIN_RUN_SPACING_S = 60.0
"""A run of a mode started less than this long ago makes a new run a no-op (06 B5.1)."""

DETAIL_NEEDED = frozenset({"phone_raw", "website_url", "hours"})
COLLECTOR_FOR_MODE: Mapping[CanaryMode, CollectMode] = {
    CanaryMode.FAST: CollectMode.FAST,
    CanaryMode.BROWSER: CollectMode.DETAILED,
}

type Gate = AbstractAsyncContextManager[Any]

_log = structlog.get_logger(__name__)


class UnfinishedJobs(Protocol):
    """The part of ``JobRepo`` the canary needs to tell whether a job is running."""

    async def list_unfinished(self) -> Sequence[Job]:
        """Return jobs that are pending or running."""


@dataclass(frozen=True, slots=True)
class CanaryDeps:
    """Collaborators of ``CanaryRunner``; ``search_gate`` and ``detail_gate`` are the process
    gates shared with jobs (``Gates.google_search`` and ``Gates.google_detail``); ``new_id``
    makes the ids of stored rows (``clock.new_uuid`` in production)."""

    clock: Clock
    rng: Rng
    settings: Settings
    health: HealthRepo
    jobs: UnfinishedJobs
    breaker: CircuitBreaker
    limiter: RateLimiter
    collectors: Mapping[CollectMode, PlaceCollector]
    detail: DetailEnricher
    search_gate: Gate
    detail_gate: Gate
    new_id: IdFactory


@dataclass(slots=True)
class _Outcome:
    verdict: CanaryVerdict
    result: CollectResult | None
    format_changed: bool = False


class CanaryRunner:
    """Runs one canary search per call and stores a ``canary_run`` row and a drift sample."""

    def __init__(self, deps: CanaryDeps) -> None:
        self._d = deps
        self._thresholds = CanaryThresholds.from_settings(deps.settings)

    async def run(self, mode: CanaryMode) -> CanaryRun | None:
        """Run the canary of ``mode``; ``None`` when disabled or a run started under 60 s ago."""
        d = self._d
        if not d.settings.canary_enabled:
            return None
        started = d.clock.now()
        previous = await d.health.last_canary_runs(mode, HISTORY)
        if previous and (started - previous[0].started_at).total_seconds() < MIN_RUN_SPACING_S:
            return None
        if any(job.status is JobStatus.RUNNING for job in await d.jobs.list_unfinished()):
            return await self._skip(mode, started, "busy", previous)
        async with d.search_gate:
            decision = await d.breaker.allow(TARGET_GOOGLE_SEARCH)
            if not decision.allowed:
                return await self._skip(mode, started, "breaker_open", previous)
            outcome = await self._search(mode)
        if mode is CanaryMode.FAST and outcome.result is not None and outcome.result.places:
            await self._detail_probe(outcome)
        return await self._store(mode, started, outcome, previous)

    async def _search(self, mode: CanaryMode) -> _Outcome:
        d = self._d
        collector = d.collectors[COLLECTOR_FOR_MODE[mode]]
        query = canary_query(d.settings)
        try:
            await d.limiter.acquire(TARGET_GOOGLE_SEARCH)
            result = await run_with_timeout(d.clock.sleep(CALL_TIMEOUT_S), collector.collect(query))
        except FormatChanged:
            return _Outcome(_verdict(CanaryOutcome.FAIL, "format_changed"), None, True)
        except TimeoutError:
            return _Outcome(_verdict(CanaryOutcome.ERROR, "timeout"), None)
        except Exception as exc:  # boundary: any failure is an ERROR outcome (06 B5.1)
            _log.error("canary.error", target=TARGET_GOOGLE_SEARCH, error=type(exc).__name__)
            return _Outcome(_verdict(CanaryOutcome.ERROR, f"error:{type(exc).__name__}"), None)
        if result.block is not None:
            await self._record_block(result.block)
        else:
            await d.breaker.record_success(TARGET_GOOGLE_SEARCH)
        return _Outcome(evaluate(result, self._thresholds), result)

    async def _detail_probe(self, outcome: _Outcome) -> None:
        d = self._d
        if outcome.result is None or outcome.verdict.outcome is CanaryOutcome.BLOCKED:
            return
        place = outcome.result.places[0]
        reason: str | None = None
        async with d.detail_gate:
            decision = await d.breaker.allow(TARGET_GOOGLE_DETAIL)
            if not decision.allowed:
                _add_reason(outcome, "detail:breaker_open", escalate=False)
                return
            try:
                await d.limiter.acquire(TARGET_GOOGLE_DETAIL)
                detail = await run_with_timeout(
                    d.clock.sleep(CALL_TIMEOUT_S), d.detail.enrich(place, DETAIL_NEEDED)
                )
            except TimeoutError:
                reason = "detail:timeout"
            except Exception as exc:  # boundary: a failed probe adds a WARN reason (06 B5.1)
                reason = f"detail:error:{type(exc).__name__}"
            else:
                if detail.block is not None:
                    await self._record_block(detail.block)
                    reason = f"detail:blocked:{detail.block.kind}"
                else:
                    await d.breaker.record_success(TARGET_GOOGLE_DETAIL)
                    if not detail.filled:
                        _add_reason(outcome, "detail:empty", escalate=False)
        if reason is not None:
            _add_reason(outcome, reason, escalate=True)

    async def _record_block(self, block: BlockSignal) -> None:
        d = self._d
        await d.breaker.record_failure(block.target, cause_from_block(block.kind))
        event = BlockEvent(
            target=block.target, kind=block.kind, detail=block.detail, observed_at=block.observed_at
        )
        await d.health.add_block_event(event)
        _log.warning("block.detected", target=block.target, kind=block.kind, source="canary")

    async def _skip(
        self, mode: CanaryMode, started: datetime, reason: str, previous: Sequence[CanaryRun]
    ) -> CanaryRun:
        outcome = _Outcome(_verdict(CanaryOutcome.SKIPPED, reason), None)
        return await self._store(mode, started, outcome, previous, drift=False)

    async def _store(
        self,
        mode: CanaryMode,
        started: datetime,
        outcome: _Outcome,
        previous: Sequence[CanaryRun],
        *,
        drift: bool = True,
    ) -> CanaryRun:
        d = self._d
        finished = d.clock.now()
        verdict = outcome.verdict
        result = outcome.result
        run = CanaryRun(
            id=self._d.new_id(),
            mode=mode,
            started_at=started,
            finished_at=finished,
            duration_ms=max(int((finished - started) / timedelta(milliseconds=1)), 0),
            outcome=verdict.outcome,
            reasons=verdict.reasons,
            places=0 if result is None else len(result.places),
            fill_rates=verdict.fill_rates,
            fallback_ratios=verdict.fallback_ratios,
            block_kind=None if result is None or result.block is None else result.block.kind,
            format_changed=outcome.format_changed,
            next_due_at=next_due_at(
                d.settings,
                d.rng,
                mode=mode,
                started_at=started,
                outcome=verdict.outcome,
                previous=previous,
            ),
        )
        await d.health.add_canary_run(run)
        if drift:
            await d.health.add_drift_sample(self._sample(run, result))
        _log_finished(run)
        return run

    def _sample(self, run: CanaryRun, result: CollectResult | None) -> DriftSample:
        places = () if result is None else result.places
        return DriftSample(
            id=self._d.new_id(),
            source=DriftSource.CANARY,
            ref_id=str(run.id),
            recorded_at=run.finished_at or run.started_at,
            places=len(places),
            fill=fill_counts(places, self._thresholds.fields),
            fallback_hits={} if result is None else result.fallback_hits,
            warnings=0 if result is None else len(result.warnings),
            format_changed=run.format_changed,
        )


def _verdict(outcome: CanaryOutcome, reason: str) -> CanaryVerdict:
    return CanaryVerdict(outcome, (reason,), {}, {})


def _add_reason(outcome: _Outcome, reason: str, *, escalate: bool) -> None:
    verdict = outcome.verdict
    level = verdict.outcome
    if escalate:
        level = worst(level, CanaryOutcome.WARN)
    outcome.verdict = CanaryVerdict(
        level, (*verdict.reasons, reason), verdict.fill_rates, verdict.fallback_ratios
    )


def _log_finished(run: CanaryRun) -> None:
    fields = {
        "mode": run.mode,
        "outcome": run.outcome,
        "places": run.places,
        "duration_ms": run.duration_ms,
        "reasons": list(run.reasons),
    }
    if run.outcome is CanaryOutcome.PASS or run.outcome is CanaryOutcome.SKIPPED:
        _log.info("canary.finished", **fields)
    elif run.outcome is CanaryOutcome.FAIL:
        _log.error("canary.finished", **fields)
    else:
        _log.warning("canary.finished", **fields)
