"""Fakes for the enrichment ports: fetcher, renderer, site crawler and domain verifier."""

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from leadatlas.domain import (
    CheckOutcome,
    Clock,
    EnrichMode,
    FetchResult,
    FetchStatus,
    ListingHints,
    MailCheck,
    WebsiteProfile,
)

DNS_ERROR_TEXT = "dns: no such host"
UNSCRIPTED_DOMAIN = CheckOutcome(
    succeeded=False, valid=None, exists=None, reason="fake: no scripted result"
)
"""What ``FakeDomainVerifier`` reports for a domain without a script."""


def dns_error(url: str) -> FetchResult:
    """Return the result of fetching a URL whose host does not resolve."""
    return FetchResult(
        status=FetchStatus.DNS_ERROR,
        url=url,
        final_url=None,
        http_status=None,
        content_type=None,
        html=None,
        elapsed_ms=0,
        error=DNS_ERROR_TEXT,
    )


@dataclass(frozen=True, slots=True)
class FetchCall:
    """One ``fetch`` call."""

    url: str
    timeout_s: float
    max_bytes: int


@dataclass(frozen=True, slots=True)
class RenderCall:
    """One ``render`` call."""

    url: str
    timeout_s: float


@dataclass(frozen=True, slots=True)
class CrawlCall:
    """One ``crawl`` call."""

    website_url: str
    hints: ListingHints
    mode: EnrichMode


class FakeFetcher:
    """Maps URLs to preset results; an unknown URL gives ``DNS_ERROR``."""

    def __init__(self, pages: Mapping[str, FetchResult] | None = None) -> None:
        self._pages = dict(pages or {})
        self.calls: list[FetchCall] = []

    async def fetch(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        """Return the preset result for ``url``."""
        self.calls.append(FetchCall(url=url, timeout_s=timeout_s, max_bytes=max_bytes))
        return self._pages.get(url) or dns_error(url)


class FakeRenderer:
    """Maps URLs to preset rendered results; an unknown URL gives ``DNS_ERROR``."""

    def __init__(self, pages: Mapping[str, FetchResult] | None = None) -> None:
        self._pages = dict(pages or {})
        self.calls: list[RenderCall] = []

    async def render(self, url: str, *, timeout_s: float) -> FetchResult:
        """Return the preset result for ``url``."""
        self.calls.append(RenderCall(url=url, timeout_s=timeout_s))
        return self._pages.get(url) or dns_error(url)


class FakeSiteCrawler:
    """Maps website URLs to preset profiles; an unknown URL gives an unreachable profile."""

    def __init__(self, clock: Clock, profiles: Mapping[str, WebsiteProfile] | None = None) -> None:
        self._clock = clock
        self._profiles = dict(profiles or {})
        self.calls: list[CrawlCall] = []

    async def crawl(
        self, website_url: str, hints: ListingHints, mode: EnrichMode
    ) -> WebsiteProfile:
        """Return the preset profile for ``website_url``."""
        self.calls.append(CrawlCall(website_url=website_url, hints=hints, mode=mode))
        return self._profiles.get(website_url) or self._unreachable(website_url, mode)

    def _unreachable(self, website_url: str, mode: EnrichMode) -> WebsiteProfile:
        host = (urlsplit(website_url).hostname or "").lower()
        return WebsiteProfile(
            domain=host.removeprefix("www."),
            start_url=website_url,
            final_url=None,
            fetch_status=FetchStatus.DNS_ERROR,
            enrich_mode=mode,
            pages_crawled=0,
            title=None,
            description=None,
            contacts=(),
            tech=None,
            mismatch=False,
            email_host=None,
            error=DNS_ERROR_TEXT,
            crawled_at=self._clock.now(),
        )


class FakeDomainVerifier:
    """Maps domains to preset outcomes; an unknown domain gives a check that did not run."""

    def __init__(self, results: Mapping[str, MailCheck] | None = None) -> None:
        self._results = dict(results or {})
        self.checked: list[str] = []

    async def check_mail_domain(self, domain: str) -> MailCheck:
        """Return the preset outcome for ``domain``."""
        self.checked.append(domain)
        return self._results.get(domain, (UNSCRIPTED_DOMAIN, None))
