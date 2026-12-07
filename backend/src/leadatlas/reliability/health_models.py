"""Read models of the health summary (06 B6). They hold no proxy URL, secret or page content."""

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from leadatlas.domain import (
    BlockEvent,
    BreakerState,
    CanaryMode,
    CanaryOutcome,
    FailureCause,
    QueueStats,
)
from leadatlas.domain.base import DomainModel, Ratios


class HealthLevel(StrEnum):
    """Level of one component; ``disabled`` (canary switched off) counts as ``ok``."""

    OK = "ok"
    WARN = "warn"
    CRITICAL = "critical"
    DISABLED = "disabled"


_RANK = {HealthLevel.OK: 0, HealthLevel.DISABLED: 0, HealthLevel.WARN: 1, HealthLevel.CRITICAL: 2}


def worst_level(*levels: HealthLevel) -> HealthLevel:
    """The most severe level; ``disabled`` ranks as ``ok``; no levels gives ``ok``."""
    result = HealthLevel.OK
    for level in levels:
        if _RANK[level] > _RANK[result]:
            result = level
    return result


class DatabaseHealth(DomainModel):
    """Database ping result."""

    level: HealthLevel
    reachable: bool
    latency_ms: int | None = None
    error: str | None = None


class WorkerHealth(DomainModel):
    """Age of the newest worker heartbeat."""

    level: HealthLevel
    last_seen_at: datetime | None = None
    age_s: float | None = None


class BreakerView(DomainModel):
    """One breaker as shown by the health endpoints."""

    target: str
    state: BreakerState
    last_cause: FailureCause | None = None
    retry_after_s: float | None = None
    multiplier: int = 1
    opened_at: datetime | None = None


class BreakersHealth(DomainModel):
    """Google and Nominatim breakers always listed; ``site:*`` summarised."""

    level: HealthLevel
    targets: tuple[BreakerView, ...]
    sites_open: int = 0
    sites_recent: tuple[BreakerView, ...] = ()


class CanaryModeHealth(DomainModel):
    """Last run of one canary mode and the level derived from the recent runs."""

    mode: CanaryMode
    level: HealthLevel
    outcome: CanaryOutcome | None = None
    started_at: datetime | None = None
    age_s: float | None = None
    reasons: tuple[str, ...] = ()
    next_due_at: datetime | None = None


class CanaryHealth(DomainModel):
    """Canary component: worst level over the modes."""

    level: HealthLevel
    modes: tuple[CanaryModeHealth, ...] = ()


class ParserHealth(DomainModel):
    """Parser drift over the last 24 hours."""

    level: HealthLevel
    places: int = 0
    fill_rates: Ratios = Field(default_factory=dict, validate_default=True)
    fallback_ratios: Ratios = Field(default_factory=dict, validate_default=True)
    last_format_changed_at: datetime | None = None
    reasons: tuple[str, ...] = ()


class QueueHealth(DomainModel):
    """Queue depth and the level derived from it."""

    level: HealthLevel
    stats: QueueStats


class BlocksHealth(DomainModel):
    """Recent block events and counts."""

    level: HealthLevel
    recent: tuple[BlockEvent, ...] = ()
    last_1h: int = 0
    last_24h: int = 0


class HealthSnapshot(DomainModel):
    """The whole health summary; ``status`` is the worst component level."""

    status: HealthLevel
    generated_at: datetime
    database: DatabaseHealth
    worker: WorkerHealth
    breakers: BreakersHealth
    canary: CanaryHealth
    parser: ParserHealth
    queue: QueueHealth
    blocks: BlocksHealth
