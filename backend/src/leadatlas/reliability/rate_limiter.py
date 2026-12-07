"""Process-local rate limiter: minimum interval with jitter plus an optional token bucket (06 B2).

State is process-local. That is correct while exactly one worker process talks to Google and to
websites; a second worker needs the Postgres slot reservation described in 06 B2 behind the
same ``RateLimiter`` port.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import structlog

from leadatlas.domain import Clock, Rng, Settings
from leadatlas.reliability.limits import LimitTable, TargetLimit, limits_from_settings

MAX_SITE_STATES = 2000
"""Above this many ``site:*`` states, idle ones are evicted (06 B2)."""

_EPSILON_S = 1e-9
"""Waits shorter than this are float noise and are not slept."""

_log = structlog.get_logger(__name__)


class TokenBucket:
    """A continuously refilling token bucket; starts full."""

    def __init__(self, capacity: int, refill_per_s: float, now: datetime) -> None:
        self._capacity = float(capacity)
        self._refill_per_s = refill_per_s
        self._tokens = float(capacity)
        self._updated_at = now

    def _refill(self, now: datetime) -> None:
        elapsed = max((now - self._updated_at).total_seconds(), 0.0)
        self._tokens = min(self._capacity, self._tokens + elapsed * self._refill_per_s)
        self._updated_at = max(now, self._updated_at)

    def time_until_token(self, now: datetime) -> float:
        """Seconds until one whole token is available (0 when one is available now)."""
        self._refill(now)
        if self._tokens >= 1.0:
            return 0.0
        return (1.0 - self._tokens) / self._refill_per_s

    def take(self, now: datetime) -> None:
        """Consume one token; the caller has waited ``time_until_token`` first."""
        self._refill(now)
        self._tokens = max(self._tokens - 1.0, 0.0)


@dataclass(slots=True)
class _TargetState:
    limit: TargetLimit
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_allowed_at: datetime | None = None
    bucket: TokenBucket | None = None
    users: int = 0


class LocalRateLimiter:
    """Implements the ``RateLimiter`` port for one process.

    Each target has its own lock, so waiters on one target are served first-in first-out and
    different targets never wait for each other. A waiter cancelled while sleeping consumes no
    slot.
    """

    def __init__(self, clock: Clock, rng: Rng, limits: LimitTable) -> None:
        self._clock = clock
        self._rng = rng
        self._limits = limits
        self._states: dict[str, _TargetState] = {}

    @classmethod
    def from_settings(cls, settings: Settings, clock: Clock, rng: Rng) -> "LocalRateLimiter":
        """Build a limiter with the limits of 06 B2 taken from ``settings``."""
        return cls(clock, rng, limits_from_settings(settings))

    @property
    def state_count(self) -> int:
        """Number of targets with pacing state in memory."""
        return len(self._states)

    async def acquire(self, target: str) -> None:
        """Wait until a request to ``target`` is allowed, then reserve the slot.

        Raises ``InvalidInput`` for a target key that has no limit.
        """
        state = self._state(target)
        state.users += 1
        try:
            async with state.lock:
                await self._wait_for_slot(target, state)
                now = self._clock.now()
                if state.bucket is not None:
                    state.bucket.take(now)
                state.next_allowed_at = now + timedelta(seconds=self._gap(state.limit))
        finally:
            state.users -= 1

    async def _wait_for_slot(self, target: str, state: _TargetState) -> None:
        while True:
            wait = self._wait_s(state, self._clock.now())
            if wait <= _EPSILON_S:
                return
            _log.debug("limiter.wait", target=target, wait_s=round(wait, 3))
            await self._clock.sleep(wait)

    @staticmethod
    def _wait_s(state: _TargetState, now: datetime) -> float:
        wait = 0.0
        if state.next_allowed_at is not None:
            wait = (state.next_allowed_at - now).total_seconds()
        if state.bucket is not None:
            wait = max(wait, state.bucket.time_until_token(now))
        return max(wait, 0.0)

    def _gap(self, limit: TargetLimit) -> float:
        jitter = limit.jitter_low_s
        if limit.jitter_low_s != limit.jitter_high_s:
            jitter = self._rng.uniform(limit.jitter_low_s, limit.jitter_high_s)
        return max(limit.min_interval_s + jitter, 0.0)

    def _state(self, target: str) -> _TargetState:
        state = self._states.get(target)
        if state is not None:
            return state
        limit = self._limits.lookup(target)
        if self._limits.is_site(target):
            self._evict_idle_sites()
        state = _TargetState(limit=limit)
        if limit.bucket_capacity is not None and limit.bucket_refill_per_s is not None:
            state.bucket = TokenBucket(
                limit.bucket_capacity, limit.bucket_refill_per_s, self._clock.now()
            )
        self._states[target] = state
        return state

    def _evict_idle_sites(self) -> None:
        sites = [t for t in self._states if self._limits.is_site(t)]
        if len(sites) < MAX_SITE_STATES:
            return
        now = self._clock.now()
        for target in sites:
            state = self._states[target]
            idle = state.users == 0 and not state.lock.locked()
            past = state.next_allowed_at is None or state.next_allowed_at <= now
            if idle and past:
                del self._states[target]
