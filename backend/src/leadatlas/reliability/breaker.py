"""Circuit breaker with per-target serialisation and write-through persistence (06 B3.3, B3.4)."""

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta

import structlog

from leadatlas.domain import (
    SITE_TARGET_PREFIX,
    BreakerDecision,
    BreakerRecord,
    BreakerState,
    Clock,
    FailureCause,
    HealthRepo,
    InvalidInput,
    StorageError,
)
from leadatlas.reliability.breaker_policy import (
    ALLOW_EVENT,
    SUCCESS_EVENT,
    BreakerEvent,
    BreakerPolicy,
    StepResult,
    failure_event,
    is_expired,
    new_record,
    step,
)

MAX_SITE_RECORDS = 1000
"""At most this many ``site:*`` records stay in memory; idle closed ones go first (06 B3.4)."""

_log = structlog.get_logger(__name__)


@dataclass(slots=True)
class _Slot:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    record: BreakerRecord | None = None
    loaded: bool = False
    dirty: bool = False
    users: int = 0


class PersistentCircuitBreaker:
    """Implements the ``CircuitBreaker`` port over ``HealthRepo``.

    Every call takes the target's lock, runs the pure ``step``, writes the record through when
    the transition matters after a restart, and releases the lock. The stored record is loaded
    on first touch, so an open breaker stays open across a restart. A failed write keeps the
    in-memory change, is logged, and is retried by the next call on that target.
    """

    def __init__(self, health: HealthRepo, clock: Clock, policy: BreakerPolicy) -> None:
        self._health = health
        self._clock = clock
        self._policy = policy
        self._slots: dict[str, _Slot] = {}

    @property
    def targets(self) -> tuple[str, ...]:
        """Targets whose state is currently held in memory."""
        return tuple(self._slots)

    async def allow(self, target: str) -> BreakerDecision:
        """Decide whether a request to ``target`` may proceed now."""
        result = await self._apply(target, ALLOW_EVENT)
        if result.decision is None:  # pragma: no cover - step always decides allow events
            msg = "breaker step returned no decision for an allow event"
            raise InvalidInput(msg)
        return result.decision

    async def record_success(self, target: str) -> None:
        """Record that a request to ``target`` succeeded."""
        await self._apply(target, SUCCESS_EVENT)

    async def record_failure(self, target: str, cause: FailureCause) -> None:
        """Record that a request to ``target`` failed because of ``cause``."""
        await self._apply(target, failure_event(cause))

    async def snapshot(self, target: str) -> BreakerRecord:
        """Return the current record of ``target`` (a fresh closed one if none exists)."""
        slot = self._slot(target)
        slot.users += 1
        try:
            async with slot.lock:
                return await self._load(target, slot)
        finally:
            slot.users -= 1

    async def sweep(self) -> int:
        """Drop idle records (row 15) in memory and in storage; return rows deleted in storage.

        Also trims ``site:*`` records in memory to ``MAX_SITE_RECORDS``, least recently
        updated closed ones first.
        """
        now = self._clock.now()
        for target, slot in list(self._slots.items()):
            idle = slot.users == 0 and not slot.lock.locked() and not slot.dirty
            if idle and (slot.record is None or is_expired(slot.record, now, self._policy)):
                del self._slots[target]
        self._trim_sites()
        before = now - timedelta(seconds=self._policy.entry_ttl_s)
        return await self._health.delete_breakers_idle_since(before)

    async def _apply(self, target: str, event: BreakerEvent) -> StepResult:
        slot = self._slot(target)
        slot.users += 1
        try:
            async with slot.lock:
                record = await self._load(target, slot)
                now = self._clock.now()
                if is_expired(record, now, self._policy):
                    record = new_record(target, now)
                result = step(record, event, now, self._policy)
                slot.record = result.record
                if result.persist or slot.dirty:
                    await self._save(slot, result.record)
                _log_transition(record, result)
                return result
        finally:
            slot.users -= 1

    def _slot(self, target: str) -> _Slot:
        slot = self._slots.get(target)
        if slot is None:
            self._policy.threshold(target)  # rejects unknown target keys
            slot = _Slot()
            self._slots[target] = slot
        return slot

    async def _load(self, target: str, slot: _Slot) -> BreakerRecord:
        if not slot.loaded:
            slot.record = await self._health.load_breaker(target)
            slot.loaded = True
        if slot.record is None:
            slot.record = new_record(target, self._clock.now())
        return slot.record

    async def _save(self, slot: _Slot, record: BreakerRecord) -> None:
        # Dirty until the write is confirmed, so a cancelled or failed save is retried.
        slot.dirty = True
        try:
            await self._health.save_breaker(record)
        except StorageError as exc:
            _log.error("breaker.save_failed", target=record.target, error=str(exc))
            return
        slot.dirty = False

    def _trim_sites(self) -> None:
        sites = [
            (slot.record.updated_at, target)
            for target, slot in self._slots.items()
            if target.startswith(SITE_TARGET_PREFIX)
            and slot.record is not None
            and slot.record.state is BreakerState.CLOSED
            and slot.users == 0
            and not slot.lock.locked()
            and not slot.dirty
        ]
        site_total = sum(1 for t in self._slots if t.startswith(SITE_TARGET_PREFIX))
        excess = site_total - MAX_SITE_RECORDS
        for _, target in sorted(sites)[: max(excess, 0)]:
            del self._slots[target]


def _log_transition(before: BreakerRecord, result: StepResult) -> None:
    after = result.record
    if after.state is before.state:
        return
    if after.state is BreakerState.OPEN:
        _log.warning(
            "breaker.opened",
            target=after.target,
            cause=after.last_cause,
            multiplier=after.multiplier,
            open_until=after.open_until.isoformat() if after.open_until else None,
            row=result.row,
        )
    else:
        _log.info("breaker.state", target=after.target, state=after.state, row=result.row)
