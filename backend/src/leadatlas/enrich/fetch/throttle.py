"""Limiter and breaker bookkeeping shared by the fetcher and the renderer (04 section 1.8)."""

import math
from dataclasses import dataclass

from leadatlas.domain import CircuitBreaker, FailureCause, RateLimiter, site_target
from leadatlas.enrich.fetch.urls import site_key_host


@dataclass(frozen=True, slots=True)
class Verdict:
    """What one hop records on the breaker: nothing, a success, or a failure with a cause."""

    record: bool
    cause: FailureCause | None = None


NO_RECORD = Verdict(record=False)
SUCCESS = Verdict(record=True)


def failure(cause: FailureCause) -> Verdict:
    """Return the verdict for a failed hop."""
    return Verdict(record=True, cause=cause)


def site_key(host: str) -> str:
    """Return the limiter and breaker key ``site:<registrable domain or IP>`` of ``host``."""
    return site_target(site_key_host(host))


class SiteGate:
    """Breaker check, limiter wait and exactly one breaker record per hop."""

    def __init__(self, limiter: RateLimiter, breaker: CircuitBreaker) -> None:
        self._limiter = limiter
        self._breaker = breaker

    async def enter(self, key: str) -> str | None:
        """Ask the breaker, then wait for the limiter; return the error text when refused."""
        decision = await self._breaker.allow(key)
        if not decision.allowed:
            wait = math.ceil(decision.retry_after_s or 0.0)
            return f"breaker: open, retry in {wait}s"
        await self._limiter.acquire(key)
        return None

    async def record(self, key: str, verdict: Verdict) -> None:
        """Record ``verdict`` on the breaker (nothing for ``NO_RECORD``)."""
        if not verdict.record:
            return
        if verdict.cause is None:
            await self._breaker.record_success(key)
        else:
            await self._breaker.record_failure(key, verdict.cause)
