"""Operational state: breakers, canary runs, drift, blocks, queue and job signals (01 §3.8)."""

import uuid
from collections.abc import Mapping
from typing import Annotated, Self

from pydantic import Field, model_validator

from leadatlas.domain.base import (
    FREEZE_MAPPING,
    MAPPING_AS_DICT,
    Counts,
    DomainModel,
    JsonValue,
    NonNegativeInt,
    Ratios,
    UtcDatetime,
)
from leadatlas.domain.enums import (
    BlockKind,
    BreakerState,
    CanaryMode,
    CanaryOutcome,
    DriftSource,
    FailureCause,
    JobSignalType,
    JobStage,
)
from leadatlas.domain.ids import JobId


class BreakerRecord(DomainModel):
    """Persisted circuit-breaker state of one target (06-jobs-reliability.md B3.1).

    An ``OPEN`` record knows when it opened and until when.
    """

    target: str = Field(min_length=1)
    state: BreakerState = BreakerState.CLOSED
    consecutive_failures: NonNegativeInt = 0
    multiplier: int = Field(default=1, ge=1, description="cooldown multiplier, doubles on re-open")
    last_cause: FailureCause | None = None
    opened_at: UtcDatetime | None = None
    open_until: UtcDatetime | None = None
    trials_started: NonNegativeInt = 0
    trials_succeeded: NonNegativeInt = 0
    last_trial_at: UtcDatetime | None = None
    updated_at: UtcDatetime

    @model_validator(mode="after")
    def _check_state(self) -> Self:
        if self.state is BreakerState.OPEN and (self.opened_at is None or self.open_until is None):
            msg = "an open breaker needs opened_at and open_until"
            raise ValueError(msg)
        if self.trials_succeeded > self.trials_started:
            msg = "trials_succeeded must not exceed trials_started"
            raise ValueError(msg)
        return self


class CanaryRun(DomainModel):
    """One known-answer search and its verdict (06-jobs-reliability.md B5.4)."""

    id: uuid.UUID
    mode: CanaryMode
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    duration_ms: NonNegativeInt | None = None
    outcome: CanaryOutcome
    reasons: tuple[str, ...] = ()
    places: NonNegativeInt = 0
    fill_rates: Ratios = Field(default_factory=dict, validate_default=True)
    fallback_ratios: Ratios = Field(default_factory=dict, validate_default=True)
    block_kind: BlockKind | None = None
    format_changed: bool = False
    next_due_at: UtcDatetime


class DriftSample(DomainModel):
    """Parser field fill and fallback counts from one job stage or canary run (06 B5.5)."""

    id: uuid.UUID
    source: DriftSource
    ref_id: str | None = Field(default=None, description="job id or canary run id")
    stage: JobStage | None = None
    recorded_at: UtcDatetime
    places: NonNegativeInt = 0
    fill: Counts = Field(default_factory=dict, validate_default=True)
    fallback_hits: Counts = Field(default_factory=dict, validate_default=True)
    warnings: NonNegativeInt = 0
    format_changed: bool = False


class BlockEvent(DomainModel):
    """One observed block, kept for the health view."""

    target: str
    kind: BlockKind
    detail: str | None = None
    job_id: JobId | None = None
    observed_at: UtcDatetime


class QueueStats(DomainModel):
    """Depth of the task queue per task name."""

    ready: Counts = Field(default_factory=dict, validate_default=True)
    running: Counts = Field(default_factory=dict, validate_default=True)
    oldest_ready_age_s: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    dead_24h: NonNegativeInt = 0


class JobSignal(DomainModel):
    """A wake-up signal about one job; the job row stays the source of truth (06 A8)."""

    job_id: JobId
    type: JobSignalType
    data: Annotated[Mapping[str, JsonValue], FREEZE_MAPPING, MAPPING_AS_DICT] = Field(
        default_factory=dict, validate_default=True
    )
