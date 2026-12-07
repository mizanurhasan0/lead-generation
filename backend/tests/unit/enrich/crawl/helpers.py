# ruff: noqa: ARG002, PLR0913 - fakes mirror real signatures; test rig options
"""Test doubles for the crawler: scripted site fetcher, stub analyzer and phone normalizer."""

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from leadatlas.domain import (
    Contact,
    ContactKind,
    EnrichMode,
    FetchResult,
    FetchStatus,
    ListingHints,
    PageDoc,
    PhoneLineType,
    PhoneNumber,
    Settings,
    SocialPlatform,
    TechProfile,
    WebsiteProfile,
)
from leadatlas.enrich.crawl.analysis import PageFindings, SiteContext
from leadatlas.enrich.crawl.crawler import DefaultSiteCrawler
from leadatlas.enrich.crawl.lists import is_social_host
from leadatlas.enrich.fetch.htmlinfo import scan_html
from tests.fakes import FakeClock, FakeRenderer
from tests.unit.enrich.fetch.helpers import fixture_text

Script = FetchResult | Callable[[], FetchResult]


def page(
    url: str,
    html: str,
    *,
    final_url: str | None = None,
    status: FetchStatus = FetchStatus.HTTP,
    headers: tuple[tuple[str, str], ...] = (),
) -> FetchResult:
    """Return a successful fetch of ``url``."""
    return FetchResult(
        status=status, url=url, final_url=final_url or url, http_status=200,
        content_type="text/html", html=html, elapsed_ms=5, headers=headers,
    )  # fmt: skip


def failed(
    url: str, status: FetchStatus, error: str, http_status: int | None = None
) -> FetchResult:
    """Return a failed fetch of ``url``."""
    return FetchResult(status=status, url=url, http_status=http_status, elapsed_ms=1, error=error)


def not_found(url: str) -> FetchResult:
    """Return a 404 answer."""
    return failed(url, FetchStatus.ERROR, "http: 404", 404)


class SiteFetcher:
    """``SafeFetcher`` + ``fetch_text`` over a URL map; unknown URLs give ``DNS_ERROR``."""

    def __init__(
        self,
        pages: Mapping[str, Script],
        *,
        robots: Mapping[str, FetchResult] | None = None,
        clock: FakeClock | None = None,
        cost_s: float = 0.0,
        delays: Mapping[str, float] | None = None,
    ) -> None:
        self.pages = dict(pages)
        self.robots = dict(robots or {})
        self.calls: list[str] = []
        self.text_calls: list[str] = []
        self._clock = clock
        self._cost_s = cost_s
        self._delays = dict(delays or {})

    async def fetch(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        self.calls.append(url)
        if url in self._delays:
            await asyncio.sleep(self._delays[url])
        if self._clock is not None and self._cost_s:
            self._clock.advance(self._cost_s)
        script = self.pages.get(url)
        if script is None:
            return failed(url, FetchStatus.DNS_ERROR, "dns: no such host")
        return script() if callable(script) else script

    async def fetch_text(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        self.text_calls.append(url)
        return self.robots.get(url) or failed(url, FetchStatus.ERROR, "http: 404", 404)


_MAILTO = re.compile(r"mailto:([^\"'?\s>]{3,80})", re.I)


@dataclass(frozen=True)
class StubFindings:
    """Contact values found on one page."""

    url: str
    emails: tuple[str, ...]
    phones: tuple[str, ...]
    socials: tuple[str, ...]


class StubAnalyzer:
    """A tiny analyzer: mailto, tel and social anchors; every value gets ``confidence``."""

    def __init__(self, confidence: float = 0.9) -> None:
        self.confidence = confidence
        self.extracted: list[PageDoc] = []
        self.ranked = 0

    def extract(self, doc: PageDoc, *, regions: tuple[str, ...]) -> PageFindings:
        self.extracted.append(doc)
        info = scan_html(doc.html)
        emails = tuple(dict.fromkeys(m.lower() for m in _MAILTO.findall(doc.html)))
        phones = tuple(dict.fromkeys(t.strip() for t in info.tel_hrefs))
        socials = tuple(dict.fromkeys(a.href for a in info.anchors if is_social_host(a.href)))
        return StubFindings(doc.url, emails, phones, socials)

    def contact_keys(self, findings: PageFindings) -> frozenset[str]:
        assert isinstance(findings, StubFindings)
        return frozenset(findings.emails + findings.phones + findings.socials)

    def rank(
        self, findings: Sequence[PageFindings], *, site: SiteContext, threshold: float
    ) -> tuple[Contact, ...]:
        self.ranked += 1
        seen: dict[tuple[ContactKind, str], list[str]] = {}
        for item in findings:
            assert isinstance(item, StubFindings)
            for kind, values in ((ContactKind.EMAIL, item.emails), (ContactKind.PHONE, item.phones),
                                 (ContactKind.SOCIAL, item.socials)):  # fmt: skip
                for value in values:
                    seen.setdefault((kind, value), []).append(item.url)
        return tuple(
            Contact(
                kind=kind,
                value=value,
                sources=tuple(dict.fromkeys(urls))[:10],
                platform=SocialPlatform.FACEBOOK if kind is ContactKind.SOCIAL else None,
                confidence=self.confidence,
                is_official=self.confidence >= threshold,
            )
            for (kind, value), urls in seen.items()
        )

    def detect_tech(
        self,
        docs: Sequence[PageDoc],
        *,
        homepage_final_url: str | None,
        headers: Sequence[tuple[str, str]],
    ) -> TechProfile:
        https = None if homepage_final_url is None else homepage_final_url.startswith("https")
        return TechProfile(https=https)

    def social_contact(self, url: str) -> Contact | None:
        return Contact(
            kind=ContactKind.SOCIAL, value=url, platform=SocialPlatform.FACEBOOK, sources=(url,),
            confidence=0.5, is_official=False,
        )  # fmt: skip


class FakePhones:
    """``PhoneNormalizer`` for a few known numbers (national form per region)."""

    NATIONAL: Mapping[str, tuple[str, str]] = {
        "+15125550142": ("(512) 555-0142", "US"),
        "+8801712345678": ("01712-345678", "BD"),
        "+15125550100": ("(512) 555-0100", "US"),
    }

    def normalize(self, raw: str, default_region: str | None) -> PhoneNumber | None:
        known = self.NATIONAL.get(raw)
        if known is None:
            return None
        return PhoneNumber(
            e164=raw, national=known[0], country_code=known[1],
            line_type=PhoneLineType.UNKNOWN, is_valid=True,
        )  # fmt: skip


HINTS = ListingHints(
    name="Brightside Bakery", phone_e164="+15125550142", category="Bakery", country_code="US"
)
HOME = fixture_text("plain/home.html")
CONTACT = fixture_text("plain/contact.html")


class Rig:
    """A crawler wired to a ``SiteFetcher``, a ``FakeRenderer`` and a ``StubAnalyzer``."""

    def __init__(
        self,
        pages: Mapping[str, Script],
        *,
        settings: Settings | None = None,
        renderer: FakeRenderer | None = None,
        renders: Mapping[str, FetchResult] | None = None,
        analyzer: StubAnalyzer | None = None,
        robots: Mapping[str, FetchResult] | None = None,
        cost_s: float = 0.0,
        delays: Mapping[str, float] | None = None,
        no_renderer: bool = False,
    ) -> None:
        self.clock = FakeClock()
        self.fetcher = SiteFetcher(
            pages, robots=robots, clock=self.clock, cost_s=cost_s, delays=delays
        )
        self.renderer = None if no_renderer else (renderer or FakeRenderer(renders or {}))
        self.analyzer = analyzer or StubAnalyzer()
        self.crawler = DefaultSiteCrawler(
            settings or Settings(), self.fetcher, self.renderer, FakePhones(), self.clock,
            analyzer=self.analyzer,
        )  # fmt: skip

    async def crawl(
        self,
        url: str = "https://www.brightsidebakery.com/",
        mode: EnrichMode = EnrichMode.KEY_PAGES,
        hints: ListingHints = HINTS,
    ) -> WebsiteProfile:
        return await self.crawler.crawl(url, hints, mode)


SITE = "https://www.brightsidebakery.com"
H1, H2, H3, H4 = (
    f"{SITE}/", "https://brightsidebakery.com/", "http://www.brightsidebakery.com/",
    "http://brightsidebakery.com/",
)  # fmt: skip
THIN = "<html><body><p>x</p></body></html>"


def site_pages(**extra: Script) -> dict[str, Script]:
    """Return the plain fixture site, with ``extra`` URLs replaced or added."""
    pages: dict[str, Script] = {
        H1: page(H1, HOME),
        f"{SITE}/contact": page(f"{SITE}/contact", CONTACT),
        f"{SITE}/impressum": page(f"{SITE}/impressum", THIN),
        f"{SITE}/about-us": page(f"{SITE}/about-us", THIN),
        f"{SITE}/privacy-policy": page(f"{SITE}/privacy-policy", THIN),
    }
    pages.update(extra)
    return pages
