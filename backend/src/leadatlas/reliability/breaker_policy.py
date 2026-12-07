"""Pure circuit-breaker logic: policy, cause mapping and the transition table (06 B3.1, B3.2).

``step`` is a pure function of (record, event, now, policy). It performs no I/O and holds no
state, so every row of the table can be tested in isolation.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from leadatlas.domain import (
    SITE_TARGET_PREFIX,
    TARGET_GOOGLE_DETAIL,
    TARGET_GOOGLE_SEARCH,
    TARGET_NOMINATIM,
    BlockKind,
    BreakerDecision,
    BreakerRecord,
    BreakerState,
    FailureCause,
    InvalidInput,
    Settings,
)

GOOGLE_TARGETS = frozenset({TARGET_GOOGLE_SEARCH, TARGET_GOOGLE_DETAIL})

_SPECIAL_CAUSES: Mapping[BlockKind, FailureCause] = {
    BlockKind.CONSENT_WALL: FailureCause.OTHER,
    BlockKind.EMPTY_ANOMALY: FailureCause.EMPTY_HTML,
}


def cause_from_block(kind: BlockKind) -> FailureCause:
    """Map a block kind to the breaker failure cause (same-named members map one to one)."""
    special = _SPECIAL_CAUSES.get(kind)
    if special is not None:
        return special
    return FailureCause(kind.value)


@dataclass(frozen=True, slots=True)
class BreakerPolicy:
    """Thresholds, cooldowns and half-open rules of the circuit breaker."""

    google_threshold: int
    site_threshold: int
    cooldown_s: Mapping[FailureCause, float]
    max_multiplier: int
    half_open_trials: int
    trial_timeout_s: float
    half_open_retry_s: float
    entry_ttl_s: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "BreakerPolicy":
        """Read the breaker policy from settings (01 section 7.1 and 7.6)."""
        return cls(
            google_threshold=settings.breaker_google_threshold,
            site_threshold=settings.breaker_site_threshold,
            cooldown_s=settings.breaker_cooldown_s,
            max_multiplier=settings.breaker_cooldown_max_multiplier,
            half_open_trials=settings.breaker_half_open_trials,
            trial_timeout_s=settings.breaker_trial_timeout_s,
            half_open_retry_s=settings.breaker_half_open_retry_s,
            entry_ttl_s=settings.breaker_entry_ttl_s,
        )

    def threshold(self, target: str) -> int:
        """Consecutive failures that open the breaker of ``target``.

        An unknown target key raises ``InvalidInput`` (programmer error).
        """
        if target in GOOGLE_TARGETS:
            return self.google_threshold
        if target == TARGET_NOMINATIM or (
            target.startswith(SITE_TARGET_PREFIX) and len(target) > len(SITE_TARGET_PREFIX)
        ):
            return self.site_threshold
        msg = f"unknown breaker target {target!r}"
        raise InvalidInput(msg)

    def cooldown(self, cause: FailureCause, multiplier: int) -> timedelta:
        """Open duration for ``cause`` at ``multiplier``."""
        return timedelta(seconds=self.cooldown_s[cause] * multiplier)


class EventKind(StrEnum):
    """What happened to a breaker."""

    ALLOW = "allow"
    SUCCESS = "success"
    FAILURE = "failure"


@dataclass(frozen=True, slots=True)
class BreakerEvent:
    """One breaker input; ``cause`` is set for failures only."""

    kind: EventKind
    cause: FailureCause | None = None


ALLOW_EVENT = BreakerEvent(EventKind.ALLOW)
SUCCESS_EVENT = BreakerEvent(EventKind.SUCCESS)


def failure_event(cause: FailureCause) -> BreakerEvent:
    """Build the event for a failure caused by ``cause``."""
    return BreakerEvent(EventKind.FAILURE, cause)


@dataclass(frozen=True, slots=True)
class StepResult:
    """Outcome of one transition.

    ``row`` is the row of the 06 B3.2 table that applied, ``decision`` is set for allow
    events only, and ``persist`` says whether the new record must be written through.
    """

    record: BreakerRecord
    row: int
    decision: BreakerDecision | None = None
    persist: bool = False


def new_record(target: str, now: datetime) -> BreakerRecord:
    """A fresh ``CLOSED`` record for ``target``."""
    return BreakerRecord(target=target, updated_at=now)


def is_expired(record: BreakerRecord, now: datetime, policy: BreakerPolicy) -> bool:
    """Row 15: the record has been idle for longer than the entry TTL."""
    last = record.updated_at
    if record.open_until is not None and record.open_until > last:
        last = record.open_until
    return (now - last).total_seconds() > policy.entry_ttl_s


def step(
    record: BreakerRecord, event: BreakerEvent, now: datetime, policy: BreakerPolicy
) -> StepResult:
    """Apply ``event`` to ``record`` at ``now`` (rows 1 to 14 of 06 B3.2)."""
    if record.state is BreakerState.CLOSED:
        return _closed(record, event, now, policy)
    if record.state is BreakerState.OPEN:
        return _open(record, event, now)
    return _half_open(record, event, now, policy)


def _allowed(state: BreakerState) -> BreakerDecision:
    return BreakerDecision(allowed=True, state=state, retry_after_s=None)


def _denied(state: BreakerState, retry_after_s: float) -> BreakerDecision:
    return BreakerDecision(allowed=False, state=state, retry_after_s=retry_after_s)


def _closed(
    record: BreakerRecord, event: BreakerEvent, now: datetime, policy: BreakerPolicy
) -> StepResult:
    if event.kind is EventKind.ALLOW:
        return StepResult(record, 1, _allowed(BreakerState.CLOSED))
    if event.kind is EventKind.SUCCESS:
        if record.consecutive_failures == 0:
            return StepResult(record, 2)
        reset = record.model_copy(update={"consecutive_failures": 0, "updated_at": now})
        return StepResult(reset, 2, persist=True)
    cause = _cause(event)
    count = record.consecutive_failures + 1
    if count < policy.threshold(record.target):
        counted = record.model_copy(
            update={"consecutive_failures": count, "last_cause": cause, "updated_at": now}
        )
        return StepResult(counted, 3, persist=True)
    return StepResult(
        _opened(
            record, cause=cause, count=count, multiplier=record.multiplier, now=now, policy=policy
        ),
        4,
        persist=True,
    )


def _open(record: BreakerRecord, event: BreakerEvent, now: datetime) -> StepResult:
    if event.kind is not EventKind.ALLOW:
        return StepResult(record, 7)
    open_until = record.open_until
    if open_until is not None and now < open_until:
        retry = (open_until - now).total_seconds()
        return StepResult(record, 5, _denied(BreakerState.OPEN, retry))
    trial = record.model_copy(
        update={
            "state": BreakerState.HALF_OPEN,
            "trials_started": 1,
            "trials_succeeded": 0,
            "last_trial_at": now,
            "updated_at": now,
        }
    )
    return StepResult(trial, 6, _allowed(BreakerState.HALF_OPEN), persist=True)


def _half_open(
    record: BreakerRecord, event: BreakerEvent, now: datetime, policy: BreakerPolicy
) -> StepResult:
    if event.kind is EventKind.ALLOW:
        return _half_open_allow(record, now, policy)
    if event.kind is EventKind.SUCCESS:
        return _half_open_success(record, now, policy)
    cause = _cause(event)
    multiplier = min(record.multiplier * 2, policy.max_multiplier)
    count = record.consecutive_failures + 1
    return StepResult(
        _opened(record, cause=cause, count=count, multiplier=multiplier, now=now, policy=policy),
        14,
        persist=True,
    )


def _half_open_allow(record: BreakerRecord, now: datetime, policy: BreakerPolicy) -> StepResult:
    state = BreakerState.HALF_OPEN
    if record.trials_started < policy.half_open_trials:
        trial = record.model_copy(
            update={
                "trials_started": record.trials_started + 1,
                "last_trial_at": now,
                "updated_at": now,
            }
        )
        return StepResult(trial, 8, _allowed(state), persist=True)
    last_trial = record.last_trial_at or record.updated_at
    if (now - last_trial).total_seconds() > policy.trial_timeout_s:
        renewed = record.model_copy(
            update={
                "trials_started": record.trials_succeeded + 1,
                "last_trial_at": now,
                "updated_at": now,
            }
        )
        return StepResult(renewed, 10, _allowed(state), persist=True)
    return StepResult(record, 9, _denied(state, policy.half_open_retry_s))


def _half_open_success(record: BreakerRecord, now: datetime, policy: BreakerPolicy) -> StepResult:
    if record.trials_succeeded >= record.trials_started:
        return StepResult(record, 13)
    succeeded = record.trials_succeeded + 1
    if succeeded < policy.half_open_trials:
        counted = record.model_copy(update={"trials_succeeded": succeeded, "updated_at": now})
        return StepResult(counted, 11, persist=True)
    closed = record.model_copy(
        update={
            "state": BreakerState.CLOSED,
            "consecutive_failures": 0,
            "multiplier": 1,
            "trials_started": 0,
            "trials_succeeded": 0,
            "last_trial_at": None,
            "updated_at": now,
        }
    )
    return StepResult(closed, 12, persist=True)


def _opened(  # noqa: PLR0913 - one argument per field the transition sets
    record: BreakerRecord,
    *,
    cause: FailureCause,
    count: int,
    multiplier: int,
    now: datetime,
    policy: BreakerPolicy,
) -> BreakerRecord:
    return record.model_copy(
        update={
            "state": BreakerState.OPEN,
            "consecutive_failures": count,
            "multiplier": multiplier,
            "last_cause": cause,
            "opened_at": now,
            "open_until": now + policy.cooldown(cause, multiplier),
            "trials_started": 0,
            "trials_succeeded": 0,
            "last_trial_at": None,
            "updated_at": now,
        }
    )


def _cause(event: BreakerEvent) -> FailureCause:
    if event.cause is None:
        msg = "a failure event needs a cause"
        raise InvalidInput(msg)
    return event.cause
