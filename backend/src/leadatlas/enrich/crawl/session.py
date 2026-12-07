"""One crawl from seed to profile (04-enrich.md section 4.7, steps 1-6 and 9)."""

import asyncio
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from leadatlas.domain import (
    Clock,
    Contact,
    EnrichMode,
    FetchStatus,
    ListingHints,
    PageDoc,
    PageKind,
    PageRenderer,
    PhoneNormalizer,
    SafeFetcher,
    Settings,
    WebsiteProfile,
)
from leadatlas.enrich.crawl.analysis import PageAnalyzer, PageFindings, SiteContext, TextFetcher
from leadatlas.enrich.crawl.assemble import Outcome, build_profile
from leadatlas.enrich.crawl.dedup import dedup_key
from leadatlas.enrich.crawl.links import extract_links
from leadatlas.enrich.crawl.lists import cctld_region, is_social_host, phone_regions
from leadatlas.enrich.crawl.loop import CrawlLoop
from leadatlas.enrich.crawl.mismatch import MISMATCH_ERROR, listing_matches
from leadatlas.enrich.crawl.pages import Page, PageLoader
from leadatlas.enrich.crawl.probes import blind_probes
from leadatlas.enrich.crawl.queue import MANDATORY_BUCKETS, LinkQueue
from leadatlas.enrich.crawl.robots_gate import RobotsGate
from leadatlas.enrich.crawl.seeds import Identity, SeedProber, SeedReport
from leadatlas.enrich.crawl.state import CrawlRun
from leadatlas.enrich.fetch.urls import registrable_domain

KEY_LINK_BUCKET = 80
_CLEAN_HOME = frozenset({FetchStatus.HTTP, FetchStatus.RENDERED, FetchStatus.TOO_LARGE})


@dataclass(frozen=True, slots=True)
class Deps:
    """Everything a crawl needs; built once by ``DefaultSiteCrawler``."""

    settings: Settings
    fetcher: SafeFetcher
    renderer: PageRenderer | None
    phones: PhoneNormalizer
    clock: Clock
    analyzer: PageAnalyzer
    robots_fetcher: TextFetcher | None


@dataclass(slots=True)
class Evidence:
    """Pages handed to the extractors and what they gave, in crawl order."""

    docs: list[PageDoc] = field(default_factory=list)
    findings: list[PageFindings] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)
    no_progress: int = 0
    home_headers: tuple[tuple[str, str], ...] = ()


class CrawlSession:
    """Runs the homepage phase, hands the queue to ``CrawlLoop`` and assembles the profile."""

    def __init__(self, deps: Deps, run: CrawlRun, ident: Identity, hints: ListingHints) -> None:
        self.deps = deps
        self.run = run
        self.ident = ident
        self.hints = hints
        self.robots = RobotsGate(deps.settings, deps.robots_fetcher, run.remaining)
        self.loader = PageLoader(deps.settings, deps.fetcher, deps.renderer, self.robots.hop_check)
        self.outcome = Outcome(start_url=ident.start_url)
        self.evidence = Evidence()
        self.site = SiteContext(ident.input_domain, ident.input_domain, hints, ())

    async def execute(self) -> WebsiteProfile:
        """Crawl and return the profile; remote failures end up in the profile, never raised."""
        prober = SeedProber(self.loader, self.robots)
        report = SeedReport()
        page = await prober.probe(self.ident, self.run, report)
        self.outcome.robots_blocked = report.robots_blocked
        if page is None:
            return self._finish()
        page = await prober.follow_soft_redirects(page, self.run)
        if is_social_host(page.final_url):
            return self._social(page)
        if self.loader.needs_render(page):
            page = await self.loader.escalate(page, self.run)
        self._fix_site(page)
        if listing_matches(page.info, self.run.site_domain, self.hints, self.deps.phones).fired:
            self.outcome.mismatch_error = MISMATCH_ERROR
            self.run.pages_crawled = 1
            return self._finish()
        await self.extract(page, kind=PageKind.HOME, homepage=True)
        if self.run.mode is EnrichMode.HOMEPAGE or self.run.stopped:
            return self._finish()
        queue, mandatory = await self._build_queue(page)
        await CrawlLoop(self, queue, mandatory).run()
        return self._finish()

    def _social(self, page: Page) -> WebsiteProfile:
        contact = self.deps.analyzer.social_contact(page.final_url)
        self.outcome.social = True
        self.outcome.final_url = page.final_url
        self.outcome.contacts = (contact,) if contact is not None else ()
        return build_profile(self.run, self.outcome)

    def _fix_site(self, page: Page) -> None:
        host = (urlsplit(page.final_url).hostname or self.ident.listed.host).lower()
        self.run.site_domain = registrable_domain(host) or host
        self.outcome.final_url = page.final_url
        self.outcome.home = page.info
        self.outcome.home_status = page.status
        self.outcome.home_error = None if page.status in _CLEAN_HOME else page.error
        self.evidence.home_headers = page.headers
        regions = phone_regions(self.hints.country_code, page.final_url)
        self.site = SiteContext(self.run.site_domain, self.ident.input_domain, self.hints, regions)

    async def extract(self, page: Page, *, kind: PageKind, homepage: bool) -> None:
        """Hand one page to the analyzer and keep its findings in crawl order."""
        doc = PageDoc(url=page.final_url, html=page.html, is_homepage=homepage, page_kind=kind)
        analyzer = self.deps.analyzer
        findings = await asyncio.to_thread(analyzer.extract, doc, regions=self.site.regions)
        keys = analyzer.contact_keys(findings)
        evidence = self.evidence
        evidence.no_progress = 0 if keys - evidence.keys else evidence.no_progress + 1
        evidence.keys |= keys
        evidence.docs.append(doc)
        evidence.findings.append(findings)
        self.run.pages_crawled += 1
        self.run.seen.add(dedup_key(page.final_url))
        self.run.seen.add(dedup_key(page.url))

    async def _build_queue(self, home: Page) -> tuple[LinkQueue, set[str]]:
        run = self.run
        queue = LinkQueue(run.mode, run.limits, run.seen)
        links = extract_links(home.info, home.final_url, run.site_domain, depth=1)
        for link in links:
            if await self.robots.allowed(link.url):
                queue.push(link)
        probes = self.deps.settings.crawl_blind_probes
        if probes > 0 and not any(link.bucket >= KEY_LINK_BUCKET for link in links):
            parts = urlsplit(home.final_url)
            region = self.hints.country_code or cctld_region(home.final_url)
            for probe in blind_probes(f"{parts.scheme}://{parts.netloc}", region, probes):
                if await self.robots.allowed(probe.url):
                    queue.push(probe)
        mandatory = {best.key for b in MANDATORY_BUCKETS if (best := queue.best_of(b)) is not None}
        return queue, mandatory

    def rank(self) -> tuple[Contact, ...]:
        """Rank the evidence so far with the real ranking (used by the early exit)."""
        threshold = self.deps.settings.official_confidence_threshold
        return self.deps.analyzer.rank(self.evidence.findings, site=self.site, threshold=threshold)

    def _finish(self) -> WebsiteProfile:
        evidence = self.evidence
        if evidence.findings and self.outcome.mismatch_error is None:
            threshold = self.deps.settings.official_confidence_threshold
            self.outcome.contacts = self.deps.analyzer.rank(
                evidence.findings, site=self.site, threshold=threshold
            )
        if evidence.docs:
            self.outcome.tech = self.deps.analyzer.detect_tech(
                evidence.docs,
                homepage_final_url=self.outcome.final_url,
                headers=evidence.home_headers,
            )
        return build_profile(self.run, self.outcome)
