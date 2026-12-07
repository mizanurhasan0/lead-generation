"""Round-robin proxy pool with failure quarantine (06 B4). State is in memory only."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import structlog

from leadatlas.domain import TARGET_NOMINATIM, Clock, Proxy, Settings
from leadatlas.reliability.proxy import parse_proxies

MAX_QUARANTINE_S = 3600.0
"""Upper bound on one quarantine period (06 B4)."""

_log = structlog.get_logger(__name__)


@dataclass(slots=True)
class _Health:
    failures: int = 0
    times_quarantined: int = 0
    quarantined_until: datetime | None = None
    probation: bool = False


class RoundRobinProxyPool:
    """Implements the ``ProxyPool`` port.

    Each scope rotates through the proxies on its own cursor and skips quarantined ones. With
    no proxies configured, or for the ``nominatim`` scope, ``acquire`` returns ``None`` (a
    direct connection). While proxies are configured it never falls back to a direct
    connection: when all are quarantined it returns the one released first.
    """

    def __init__(
        self,
        proxies: Sequence[Proxy],
        clock: Clock,
        *,
        fail_threshold: int,
        quarantine_s: float,
    ) -> None:
        self._proxies = tuple(proxies)
        self._clock = clock
        self._fail_threshold = fail_threshold
        self._quarantine_s = quarantine_s
        self._cursors: dict[str, int] = {}
        self._health: dict[str, _Health] = {p.url.get_secret_value(): _Health() for p in proxies}

    @classmethod
    def from_settings(cls, settings: Settings, clock: Clock) -> "RoundRobinProxyPool":
        """Parse ``settings.proxies`` and build a pool; bad entries raise ``ConfigError``."""
        return cls(
            parse_proxies(settings.proxies),
            clock,
            fail_threshold=settings.proxy_fail_threshold,
            quarantine_s=settings.proxy_quarantine_s,
        )

    @property
    def labels(self) -> tuple[str, ...]:
        """The masked labels of the configured proxies, in rotation order."""
        return tuple(p.label for p in self._proxies)

    def acquire(self, scope: str) -> Proxy | None:
        """Return the next usable proxy for ``scope``, or ``None`` for a direct connection."""
        if not self._proxies or scope == TARGET_NOMINATIM:
            return None
        now = self._clock.now()
        count = len(self._proxies)
        start = self._cursors.get(scope, 0)
        for offset in range(count):
            index = (start + offset) % count
            proxy = self._proxies[index]
            if not self._is_quarantined(proxy, now):
                self._cursors[scope] = index + 1
                return proxy
        proxy = min(self._proxies, key=self._release_time)
        _log.warning("proxy.all_quarantined", scope=scope, proxy=proxy.label)
        return proxy

    def report(self, proxy: Proxy, ok: bool) -> None:
        """Mark ``proxy`` healthy, or count a failure and quarantine it at the threshold.

        A proxy released from quarantine is on probation: its next failure quarantines it
        again. Reports for unknown proxies and failures reported while quarantined (late
        reports of earlier requests) are ignored.
        """
        health = self._health.get(proxy.url.get_secret_value())
        if health is None:
            return
        if ok:
            health.failures = 0
            health.probation = False
            return
        now = self._clock.now()
        if self._is_quarantined(proxy, now):
            return
        health.failures += 1
        if health.probation or health.failures >= self._fail_threshold:
            self._quarantine(proxy, health, now)

    def _quarantine(self, proxy: Proxy, health: _Health, now: datetime) -> None:
        health.times_quarantined += 1
        seconds = min(
            self._quarantine_s * 2 ** (health.times_quarantined - 1),
            MAX_QUARANTINE_S,
        )
        health.quarantined_until = now + timedelta(seconds=seconds)
        health.failures = 0
        health.probation = True
        _log.warning(
            "proxy.quarantined",
            proxy=proxy.label,
            quarantine_s=seconds,
            times=health.times_quarantined,
        )

    def _is_quarantined(self, proxy: Proxy, now: datetime) -> bool:
        until = self._health[proxy.url.get_secret_value()].quarantined_until
        return until is not None and now < until

    def _release_time(self, proxy: Proxy) -> datetime:
        until = self._health[proxy.url.get_secret_value()].quarantined_until
        return until if until is not None else self._clock.now()
