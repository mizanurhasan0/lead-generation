"""Infrastructure ports (01-contracts.md section 4.1)."""

from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import datetime
from typing import Protocol, Self

from pydantic import SecretStr, model_validator

from leadatlas.domain.base import DomainModel, JsonValue
from leadatlas.domain.enums import (
    BreakerState,
    FailureCause,
)
from leadatlas.domain.ids import JobId
from leadatlas.domain.models import JobSignal, QueueStats

__all__ = [
    "SITE_TARGET_PREFIX",
    "TARGET_GOOGLE_DETAIL",
    "TARGET_GOOGLE_SEARCH",
    "TARGET_NOMINATIM",
    "BreakerDecision",
    "BrowserLifecycle",
    "CircuitBreaker",
    "Clock",
    "JobSignals",
    "JsonValue",
    "Proxy",
    "ProxyPool",
    "RateLimiter",
    "Rng",
    "TaskQueue",
    "site_target",
]

TARGET_GOOGLE_SEARCH = "google.search"
TARGET_GOOGLE_DETAIL = "google.detail"
TARGET_NOMINATIM = "nominatim"
SITE_TARGET_PREFIX = "site:"


def site_target(registrable_domain: str) -> str:
    """Return the limiter and breaker key for one website domain."""
    return f"{SITE_TARGET_PREFIX}{registrable_domain}"


# ---------------------------------------------------------------- 4.1 infrastructure


class Clock(Protocol):
    """Source of the current time and of waiting."""

    def now(self) -> datetime:
        """Return the current timezone-aware UTC time."""

    async def sleep(self, seconds: float) -> None:
        """Wait for ``seconds``."""


class Rng(Protocol):
    """Source of randomness."""

    def uniform(self, a: float, b: float) -> float:
        """Return a float drawn uniformly from ``a..b``."""

    def gauss(self, mu: float, sigma: float) -> float:
        """Return a float drawn from a normal distribution."""

    def shuffle[T](self, items: Sequence[T]) -> tuple[T, ...]:
        """Return the items in a random order; the input is not modified."""


class RateLimiter(Protocol):
    """Spaces out requests per target (implemented in ``reliability``)."""

    async def acquire(self, target: str) -> None:
        """Wait until a request to ``target`` is allowed."""


class BreakerDecision(DomainModel):
    """Whether a circuit breaker lets a request through, and when to try again if not."""

    allowed: bool
    state: BreakerState
    retry_after_s: float | None = None


class CircuitBreaker(Protocol):
    """Stops calling a target that keeps failing (implemented in ``reliability``)."""

    async def allow(self, target: str) -> BreakerDecision:
        """Decide whether a request to ``target`` may proceed now."""

    async def record_success(self, target: str) -> None:
        """Record that a request to ``target`` succeeded."""

    async def record_failure(self, target: str, cause: FailureCause) -> None:
        """Record that a request to ``target`` failed because of ``cause``."""


class Proxy(DomainModel):
    """An outbound proxy. ``label`` identifies it in logs and never contains credentials."""

    url: SecretStr
    scheme: str
    label: str

    @model_validator(mode="after")
    def _check_label(self) -> Self:
        if "@" in self.label:
            msg = "proxy label must not contain credentials"
            raise ValueError(msg)
        return self


class ProxyPool(Protocol):
    """Hands out proxies per scope (implemented in ``reliability``)."""

    def acquire(self, scope: str) -> Proxy | None:
        """Return a proxy for ``scope``, or ``None`` for a direct connection."""

    def report(self, proxy: Proxy, ok: bool) -> None:
        """Report whether a request through ``proxy`` went well."""


class TaskQueue(Protocol):
    """Durable background task queue with at-least-once delivery (implemented in ``jobs``).

    A ``dedup_key`` that is already waiting makes ``enqueue`` a no-op; a duplicate of a running
    task is queued and never runs at the same time (06-jobs-reliability.md A7.4).
    """

    async def enqueue(
        self,
        task: str,
        payload: Mapping[str, JsonValue],
        *,
        dedup_key: str | None = None,
        delay_s: float | None = None,
    ) -> None:
        """Queue ``task`` with ``payload``, runnable no earlier than ``delay_s`` from now."""

    async def stats(self) -> QueueStats:
        """Return the current queue depth."""


class BrowserLifecycle(Protocol):
    """Owner of browser contexts that a cancelled job must close (``maps``, ``enrich``)."""

    async def close_contexts(self) -> int:
        """Close every open browser context and return how many were open; idempotent."""


class JobSignals(Protocol):
    """Publishes and delivers job progress signals (implemented in ``jobs``)."""

    async def publish(self, signal: JobSignal) -> None:
        """Send ``signal`` to current subscribers; a lost signal only delays an update."""

    def subscribe(self, job_id: JobId) -> AsyncIterator[JobSignal]:
        """Yield the signals of ``job_id`` until the consumer stops."""
