"""Every row of the breaker transition table (06 B3.2) against the pure ``step``."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest

from leadatlas.domain import (
    BlockKind,
    BreakerRecord,
    BreakerState,
    FailureCause,
    InvalidInput,
    Settings,
)
from leadatlas.reliability.breaker_policy import (
    ALLOW_EVENT,
    SUCCESS_EVENT,
    BreakerEvent,
    BreakerPolicy,
    EventKind,
    StepResult,
    cause_from_block,
    failure_event,
    is_expired,
    new_record,
    step,
)
from tests.fakes import DEFAULT_START

POLICY = BreakerPolicy.from_settings(Settings())
T0 = DEFAULT_START


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def rec(**fields: object) -> BreakerRecord:
    base: dict[str, object] = {"target": "google.search", "updated_at": T0}
    return BreakerRecord.model_validate({**base, **fields})


def open_rec(until: float = 300.0, multiplier: int = 1, **fields: object) -> BreakerRecord:
    return rec(
        state=BreakerState.OPEN,
        opened_at=T0,
        open_until=at(until),
        multiplier=multiplier,
        consecutive_failures=2,
        last_cause=FailureCause.CAPTCHA,
        **fields,
    )


def half_open(
    started: int, succeeded: int, last_trial: float = 0.0, **fields: object
) -> BreakerRecord:
    return rec(
        state=BreakerState.HALF_OPEN,
        opened_at=T0,
        open_until=at(0),
        trials_started=started,
        trials_succeeded=succeeded,
        last_trial_at=at(last_trial),
        **fields,
    )


@dataclass(frozen=True)
class Case:
    row: int
    record: BreakerRecord
    event: BreakerEvent
    now: float
    check: Callable[[StepResult], bool]
    persist: bool


CAPTCHA = failure_event(FailureCause.CAPTCHA)

CASES = [
    Case(1, rec(), ALLOW_EVENT, 1, lambda r: r.decision is not None and r.decision.allowed, False),
    Case(2, rec(consecutive_failures=1), SUCCESS_EVENT, 1,
         lambda r: r.record.consecutive_failures == 0, True),
    Case(3, rec(), CAPTCHA, 1,
         lambda r: r.record.consecutive_failures == 1
         and r.record.last_cause is FailureCause.CAPTCHA
         and r.record.state is BreakerState.CLOSED, True),
    Case(4, rec(consecutive_failures=1), CAPTCHA, 30,
         lambda r: r.record.state is BreakerState.OPEN and r.record.open_until == at(330), True),
    Case(5, open_rec(), ALLOW_EVENT, 100,
         lambda r: r.decision is not None and not r.decision.allowed
         and r.decision.retry_after_s == 200, False),
    Case(6, open_rec(), ALLOW_EVENT, 300,
         lambda r: r.decision is not None and r.decision.allowed
         and r.record.state is BreakerState.HALF_OPEN
         and r.record.trials_started == 1 and r.record.last_trial_at == at(300), True),
    Case(7, open_rec(), CAPTCHA, 100, lambda r: r.record == open_rec(), False),
    Case(8, half_open(1, 0), ALLOW_EVENT, 2,
         lambda r: r.decision is not None and r.decision.allowed
         and r.record.trials_started == 2 and r.record.last_trial_at == at(2), True),
    Case(9, half_open(2, 0, last_trial=1), ALLOW_EVENT, 3,
         lambda r: r.decision is not None and not r.decision.allowed
         and r.decision.retry_after_s == 5.0, False),
    Case(10, half_open(2, 1, last_trial=1), ALLOW_EVENT, 122,
         lambda r: r.decision is not None and r.decision.allowed
         and r.record.trials_started == 2 and r.record.last_trial_at == at(122), True),
    Case(11, half_open(2, 0), SUCCESS_EVENT, 2,
         lambda r: r.record.trials_succeeded == 1 and r.record.state is BreakerState.HALF_OPEN,
         True),
    Case(12, half_open(2, 1, multiplier=4), SUCCESS_EVENT, 2,
         lambda r: r.record.state is BreakerState.CLOSED and r.record.multiplier == 1
         and r.record.consecutive_failures == 0 and r.record.trials_started == 0
         and r.record.last_trial_at is None, True),
    Case(13, half_open(1, 1), SUCCESS_EVENT, 2, lambda r: r.record == half_open(1, 1), False),
    Case(14, half_open(2, 1, multiplier=2), failure_event(FailureCause.HTTP_5XX), 4,
         lambda r: r.record.state is BreakerState.OPEN and r.record.multiplier == 4
         and r.record.open_until == at(4 + 30 * 4)
         and r.record.last_cause is FailureCause.HTTP_5XX, True),
]  # fmt: skip


@pytest.mark.parametrize("case", CASES, ids=[f"row_{c.row}" for c in CASES])
def test_breaker_row(case: Case) -> None:
    result = step(case.record, case.event, at(case.now), POLICY)
    assert result.row == case.row
    assert case.check(result)
    assert result.persist is case.persist


def test_breaker_row_2_without_failures_writes_nothing() -> None:
    result = step(rec(), SUCCESS_EVENT, at(1), POLICY)
    assert result.row == 2
    assert result.persist is False


def test_breaker_row_10_lease_still_valid_at_exact_timeout() -> None:
    result = step(half_open(2, 0, last_trial=0), ALLOW_EVENT, at(120), POLICY)
    assert result.row == 9


def test_breaker_row_14_multiplier_capped() -> None:
    record = half_open(1, 0, multiplier=16)
    result = step(record, failure_event(FailureCause.HTTP_429), at(10), POLICY)
    assert result.record.multiplier == 16
    assert result.record.open_until == at(10 + 60 * 16)


def test_breaker_row_15_sweep_uses_latest_of_update_and_open_until() -> None:
    record = open_rec(until=4000)
    assert not is_expired(record, at(4000 + 3600), POLICY)
    assert is_expired(record, at(4000 + 3601), POLICY)
    assert is_expired(rec(), at(3601), POLICY)
    assert not is_expired(rec(), at(3600), POLICY)


def test_failure_event_without_cause_rejected() -> None:
    with pytest.raises(InvalidInput):
        step(rec(), BreakerEvent(EventKind.FAILURE), at(1), POLICY)


@pytest.mark.parametrize(
    ("target", "threshold"),
    [("google.search", 2), ("google.detail", 2), ("nominatim", 5), ("site:acme.example", 5)],
)
def test_threshold_per_target_class(target: str, threshold: int) -> None:
    assert POLICY.threshold(target) == threshold


@pytest.mark.parametrize("target", ["site:", "google", "other.target"])
def test_unknown_target_rejected(target: str) -> None:
    with pytest.raises(InvalidInput):
        POLICY.threshold(target)


def test_site_threshold_opens_on_fifth_failure() -> None:
    record = new_record("site:acme.example", T0)
    timeout = failure_event(FailureCause.TIMEOUT)
    for _ in range(4):
        record = step(record, timeout, at(1), POLICY).record
    assert record.state is BreakerState.CLOSED
    opened = step(record, timeout, at(1), POLICY).record
    assert opened.state is BreakerState.OPEN
    assert opened.open_until == at(16)


@pytest.mark.parametrize(
    ("kind", "cause"),
    [
        (BlockKind.CAPTCHA, FailureCause.CAPTCHA),
        (BlockKind.UNUSUAL_TRAFFIC, FailureCause.UNUSUAL_TRAFFIC),
        (BlockKind.HTTP_429, FailureCause.HTTP_429),
        (BlockKind.HTTP_403, FailureCause.HTTP_403),
        (BlockKind.HTTP_5XX, FailureCause.HTTP_5XX),
        (BlockKind.BOT_WALL, FailureCause.BOT_WALL),
        (BlockKind.TIMEOUT, FailureCause.TIMEOUT),
        (BlockKind.CONNECTION, FailureCause.CONNECTION),
        (BlockKind.CONSENT_WALL, FailureCause.OTHER),
        (BlockKind.EMPTY_ANOMALY, FailureCause.EMPTY_HTML),
    ],
)
def test_cause_from_block(kind: BlockKind, cause: FailureCause) -> None:
    assert cause_from_block(kind) is cause


def test_every_block_kind_maps() -> None:
    assert {cause_from_block(k) for k in BlockKind} <= set(FailureCause)
