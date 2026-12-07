"""Per-crawl robots.txt cache and fetch (04-enrich.md section 4.10)."""

from collections.abc import Callable
from dataclasses import dataclass

from leadatlas.domain import FetchResult, Settings
from leadatlas.enrich.crawl.analysis import TextFetcher
from leadatlas.enrich.crawl.robots import (
    ALLOW_ALL,
    DISALLOW_ALL,
    RobotsRules,
    parse_robots,
    product_token,
)
from leadatlas.enrich.fetch.urls import UrlRejected, normalise_url

MAX_ROBOTS_FETCHES = 4
ROBOTS_MAX_BYTES = 512 * 1024
_OK_MIN, _OK_MAX = 200, 299
_SERVER_MIN, _SERVER_MAX = 500, 599
ROBOTS_DISALLOWED = "robots: disallowed"


@dataclass(frozen=True, slots=True)
class RobotsVerdict:
    """Whether a URL may be fetched, and the robots fetch failure that decided it, if any."""

    allowed: bool
    failure: FetchResult | None = None


class RobotsGate:
    """Answers "may we fetch this URL?" for one crawl, fetching each origin's robots.txt once."""

    def __init__(
        self, settings: Settings, fetcher: TextFetcher | None, remaining: Callable[[], float]
    ) -> None:
        self._enabled = settings.crawl_respect_robots
        self._fetcher = fetcher
        self._timeout_s = settings.fetch_timeout_s
        self._token = product_token(settings.site_user_agent)
        self._ports = settings.fetch_allowed_ports
        self._remaining = remaining
        self._rules: dict[str, RobotsRules] = {}
        self.fetches = 0

    async def allowed(self, url: str) -> bool:
        """Return whether ``url`` may be fetched; unusable URLs are left to the fetcher."""
        return (await self.check(url)).allowed

    async def hop_check(self, url: str) -> str | None:
        """``HopCheck`` for redirect hops followed inside the fetcher (4.7 step 4)."""
        return None if await self.allowed(url) else ROBOTS_DISALLOWED

    async def check(self, url: str) -> RobotsVerdict:
        """Return the verdict for ``url``; the first check of an origin whose robots.txt could
        not be fetched at all carries that transport failure (it is the seed's attempt)."""
        if not self._enabled:
            return RobotsVerdict(allowed=True)
        target = normalise_url(url, self._ports)
        if isinstance(target, UrlRejected):
            return RobotsVerdict(allowed=True)
        rules = self._rules.get(target.origin)
        failure: FetchResult | None = None
        if rules is None:
            rules, failure = await self._load(target.origin)
            self._rules[target.origin] = rules
        return RobotsVerdict(allowed=rules.allows(target.target), failure=failure)

    async def _load(self, origin: str) -> tuple[RobotsRules, FetchResult | None]:
        # More origins than the cap are not fetched blind: without their rules they stay closed.
        if self._fetcher is None or self.fetches >= MAX_ROBOTS_FETCHES:
            return DISALLOW_ALL, None
        self.fetches += 1
        timeout = max(min(self._timeout_s, self._remaining()), 0.0)
        result = await self._fetcher.fetch_text(
            origin + "/robots.txt", timeout_s=timeout, max_bytes=ROBOTS_MAX_BYTES
        )
        status = result.http_status
        if status is None:
            # DNS, connect, TLS, timeout, unsafe target or open breaker: nothing answered, so
            # the origin stays closed and the failure is reported as the caller's attempt.
            return DISALLOW_ALL, result
        if _OK_MIN <= status <= _OK_MAX:
            rules = parse_robots(result.html, self._token) if result.html is not None else ALLOW_ALL
            return rules, None
        if _SERVER_MIN <= status <= _SERVER_MAX:
            return DISALLOW_ALL, None  # unreachable (RFC 9309 2.3.1.4)
        # 4xx, and redirect chains that end in "too many" or an https downgrade, are
        # "unavailable" (RFC 9309 2.3.1.2-2.3.1.3): no restrictions.
        return ALLOW_ALL, None
