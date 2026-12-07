"""Crawl identity, seed probing and soft redirects (04-enrich.md sections 4.2 and 4.3)."""

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from leadatlas.domain import FetchStatus
from leadatlas.enrich.crawl.dedup import strip_tracking
from leadatlas.enrich.crawl.pages import Page, PageLoader
from leadatlas.enrich.crawl.robots_gate import RobotsGate
from leadatlas.enrich.crawl.state import CrawlRun
from leadatlas.enrich.fetch.urls import NormalisedUrl, registrable_domain

MAX_SOFT_REDIRECTS = 2
MAX_REFRESH_DELAY_S = 5.0
SOFT_REDIRECT_TEXT = 200
MAX_SEED_TIMEOUTS = 2
NOT_FOUND = frozenset({"http: 404", "http: 410"})
_REFRESH = re.compile(
    r"^\s*(\d{1,4}(?:\.\d{1,3})?)\s*(?:[;,]\s*(?:url\s*=\s*)?['\"]?([^'\"]{1,2000})['\"]?)?", re.I
)


@dataclass(frozen=True, slots=True)
class Identity:
    """Who the crawl is about: the listed URL, its host and the profile domain."""

    listed: NormalisedUrl
    input_domain: str

    @property
    def start_url(self) -> str:
        """Seed variant 1, ``https://<H>/``."""
        return seed_variants(self.listed)[0]


def identity_of(listed: NormalisedUrl) -> Identity:
    """Return the crawl identity of a normalised listing URL (4.2)."""
    return Identity(listed, registrable_domain(listed.host) or listed.host.removeprefix("www."))


def seed_variants(listed: NormalisedUrl) -> list[str]:
    """Return ``https://H/``, ``https://flip(H)/``, ``http://H/``, ``http://flip(H)/``."""
    host = listed.host
    hosts = [host]
    if not listed.is_ip:
        if host.startswith("www."):
            hosts.append(host.removeprefix("www."))
        elif registrable_domain(host) == host:
            hosts.append("www." + host)
    port = "" if listed.port in {80, 443} else f":{listed.port}"
    shown = [f"[{h}]" if ":" in h else h for h in hosts]
    return [f"{scheme}://{h}{port}/" for scheme in ("https", "http") for h in shown]


@dataclass(slots=True)
class SeedReport:
    """What probing learnt besides the homepage."""

    robots_blocked: bool = False
    failures: list[str | None] = field(default_factory=list)


class SeedProber:
    """Tries the seed variants in order and applies the rules between them (4.3)."""

    def __init__(self, loader: PageLoader, robots: RobotsGate) -> None:
        self._loader = loader
        self._robots = robots

    async def probe(self, ident: Identity, run: CrawlRun, report: SeedReport) -> Page | None:
        """Return the homepage, or ``None`` when no variant (or the listed path) gave HTML."""
        dead_hosts: set[str] = set()
        timeouts = 0
        for url in seed_variants(ident.listed):
            host = url.split("://", 1)[1].split("/", 1)[0]
            if host in dead_hosts or run.remaining() <= 0:
                continue
            verdict = await self._robots.check(url)
            if verdict.failure is not None:
                result = verdict.failure  # robots.txt unreachable: that is this variant's failure
            elif not verdict.allowed:
                report.robots_blocked = True
                report.failures.append("robots")
                continue
            else:
                result = await self._loader.fetch(url, run)
            page = await self._loader.accept(url, result, run, homepage=True)
            if page is not None:
                return page
            report.failures.append(result.error)
            if result.status in {FetchStatus.UNSAFE_TARGET, FetchStatus.BLOCKED} or (
                result.error or ""
            ).startswith("breaker:"):
                return None
            if result.status is FetchStatus.DNS_ERROR:
                dead_hosts.add(host)
            if result.status is FetchStatus.TIMEOUT:
                timeouts += 1
                if timeouts >= MAX_SEED_TIMEOUTS:
                    return None
        return await self._listed_path(ident, run, report)

    async def _listed_path(self, ident: Identity, run: CrawlRun, report: SeedReport) -> Page | None:
        if ident.listed.path in {"", "/"} or not report.failures:
            return None
        if not all(error in NOT_FOUND for error in report.failures):
            return None
        query = strip_tracking(ident.listed.query)
        url = f"{ident.listed.origin}{ident.listed.path}" + (f"?{query}" if query else "")
        if not await self._robots.allowed(url):
            report.robots_blocked = True
            return None
        result = await self._loader.fetch(url, run)
        return await self._loader.accept(url, result, run, homepage=True)

    async def follow_soft_redirects(self, page: Page, run: CrawlRun) -> Page:
        """Follow at most two meta-refresh or frame redirects of a thin homepage."""
        for _ in range(MAX_SOFT_REDIRECTS):
            target = soft_redirect_target(page)
            if target is None or not await self._robots.allowed(target):
                return page
            result = await self._loader.fetch(target, run)
            nxt = await self._loader.accept(target, result, run, homepage=True)
            if nxt is None:
                return page
            page = nxt
        return page


def soft_redirect_target(page: Page) -> str | None:
    """Return the target of a meta refresh (delay at most 5 s), frameset or full-page iframe."""
    info = page.info
    if len(info.text) >= SOFT_REDIRECT_TEXT:
        return None
    target: str | None = None
    if info.refresh is not None:
        match = _REFRESH.match(info.refresh)
        if match and match.group(2) and float(match.group(1)) <= MAX_REFRESH_DELAY_S:
            target = match.group(2).strip()
    if target is None and info.frames:
        target = info.frames[0]
    if target is None and len(info.iframes) == 1:
        target = info.iframes[0]
    if target is None:
        return None
    url = urljoin(page.final_url, target)
    return url if url.startswith(("http://", "https://")) else None
