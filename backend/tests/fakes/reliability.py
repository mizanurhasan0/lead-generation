"""Fakes for the reliability ports: rate limiter, circuit breaker and proxy pool."""

from collections import defaultdict, deque
from collections.abc import Sequence

from leadatlas.domain import BreakerDecision, BreakerState, Clock, FailureCause, Proxy

ALLOW = BreakerDecision(allowed=True, state=BreakerState.CLOSED, retry_after_s=None)
"""The decision of a closed breaker."""


class FakeRateLimiter:
    """Records every ``acquire``; optionally waits ``wait_s`` on the given clock each time."""

    def __init__(self, clock: Clock | None = None, wait_s: float = 0.0) -> None:
        self._clock = clock
        self._wait_s = wait_s
        self.acquired: list[str] = []

    async def acquire(self, target: str) -> None:
        """Record the target and wait the configured time."""
        self.acquired.append(target)
        if self._clock is not None and self._wait_s > 0:
            await self._clock.sleep(self._wait_s)

    def count(self, target: str) -> int:
        """Return how often ``target`` was acquired."""
        return self.acquired.count(target)


class FakeCircuitBreaker:
    """Returns scripted decisions per target, then ``default``; records every call."""

    def __init__(self, default: BreakerDecision = ALLOW) -> None:
        self._default = default
        self._scripts: defaultdict[str, deque[BreakerDecision]] = defaultdict(deque)
        self.allow_calls: list[str] = []
        self.successes: list[str] = []
        self.failures: list[tuple[str, FailureCause]] = []

    def script(self, target: str, *decisions: BreakerDecision) -> None:
        """Queue decisions returned by the next ``allow`` calls for ``target``."""
        self._scripts[target].extend(decisions)

    async def allow(self, target: str) -> BreakerDecision:
        """Return the next scripted decision for ``target``, or the default."""
        self.allow_calls.append(target)
        script = self._scripts[target]
        return script.popleft() if script else self._default

    async def record_success(self, target: str) -> None:
        """Record a success."""
        self.successes.append(target)

    async def record_failure(self, target: str, cause: FailureCause) -> None:
        """Record a failure and its cause."""
        self.failures.append((target, cause))


class FakeProxyPool:
    """Hands out the given proxies round-robin (``None`` when empty); records every call."""

    def __init__(self, proxies: Sequence[Proxy] = ()) -> None:
        self._proxies = tuple(proxies)
        self._next = 0
        self.acquired: list[tuple[str, Proxy | None]] = []
        self.reports: list[tuple[Proxy, bool]] = []

    def acquire(self, scope: str) -> Proxy | None:
        """Return the next proxy, or ``None`` for a direct connection when the pool is empty."""
        proxy: Proxy | None = None
        if self._proxies:
            proxy = self._proxies[self._next % len(self._proxies)]
            self._next += 1
        self.acquired.append((scope, proxy))
        return proxy

    def report(self, proxy: Proxy, ok: bool) -> None:
        """Record the outcome reported for ``proxy``."""
        self.reports.append((proxy, ok))
