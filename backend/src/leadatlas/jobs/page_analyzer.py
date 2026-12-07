"""The production ``PageAnalyzer`` for ``DefaultSiteCrawler`` (04 sections 6, 7, 10; W1-12).

It wraps T1.4's pure functions: ``parse_page`` and the ``*_from_parsed`` extractors,
``rank_contacts`` and ``detect_tech``. The crawler calls ``extract`` through
``asyncio.to_thread``, so each page is parsed once, off the event loop; the parsed page is kept
in a weak map keyed by the ``PageDoc``. ``detect_tech`` (called by the crawler on the event
loop) only reads that map: a page that was never extracted is left out of tech detection
rather than parsed on the loop.
"""

import threading
import weakref
from collections.abc import Sequence
from dataclasses import dataclass

import structlog

from leadatlas.domain import Contact, ListingHints, PageDoc, PageKind, TechProfile
from leadatlas.enrich import PageFindings, SiteContext
from leadatlas.enrich.extract import (
    EmailCandidate,
    Evidence,
    ParsedPage,
    PhoneCandidate,
    SocialCandidate,
    SocialSource,
    emails_from_parsed,
    parse_page,
    parse_social_url,
    phones_from_parsed,
    socials_from_parsed,
)
from leadatlas.enrich.rank import SiteContext as RankContext
from leadatlas.enrich.rank import rank_contacts
from leadatlas.enrich.tech import detect_tech

_log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Findings:
    """The candidates of one page."""

    emails: tuple[EmailCandidate, ...]
    phones: tuple[PhoneCandidate, ...]
    socials: tuple[SocialCandidate, ...]


def _as_findings(value: PageFindings) -> Findings:
    if not isinstance(value, Findings):
        msg = "findings were not produced by ExtractorPageAnalyzer.extract"
        raise TypeError(msg)
    return value


class ExtractorPageAnalyzer:
    """``enrich.PageAnalyzer`` over the extract, rank and tech packages."""

    def __init__(
        self, *, max_per_kind: int, max_per_platform: int, official_threshold: float
    ) -> None:
        self._max_per_kind = max_per_kind
        self._threshold = official_threshold
        self._max_per_platform = max_per_platform
        self._parsed: weakref.WeakKeyDictionary[PageDoc, ParsedPage] = weakref.WeakKeyDictionary()
        self._lock = threading.Lock()

    def extract(self, doc: PageDoc, *, regions: tuple[str, ...]) -> PageFindings:
        """Parse ``doc`` once and return its email, phone and social candidates."""
        parsed = parse_page(doc)
        with self._lock:
            self._parsed[doc] = parsed
        return Findings(
            emails=emails_from_parsed(parsed),
            phones=phones_from_parsed(parsed, regions=regions),
            socials=socials_from_parsed(parsed),
        )

    def contact_keys(self, findings: PageFindings) -> frozenset[str]:
        """Distinct contact values of one page."""
        found = _as_findings(findings)
        return frozenset(
            [e.email for e in found.emails]
            + [p.e164 for p in found.phones]
            + [s.url for s in found.socials]
        )

    def rank(
        self, findings: Sequence[PageFindings], *, site: SiteContext, threshold: float
    ) -> tuple[Contact, ...]:
        """``rank_contacts`` over every page's candidates in crawl order."""
        pages = [_as_findings(f) for f in findings]
        context = RankContext(site.site_domain, site.input_domain, site.hints, site.regions)
        return rank_contacts(
            [e for page in pages for e in page.emails],
            [p for page in pages for p in page.phones],
            [s for page in pages for s in page.socials],
            site=context,
            threshold=threshold,
            max_per_kind=self._max_per_kind,
            max_per_platform=self._max_per_platform,
        )

    def detect_tech(
        self,
        docs: Sequence[PageDoc],
        *,
        homepage_final_url: str | None,
        headers: Sequence[tuple[str, str]],
    ) -> TechProfile:
        """``detect_tech`` over the pages already parsed by ``extract`` (never parses)."""
        pages = [page for doc in docs if (page := self._page(doc)) is not None]
        if len(pages) < len(docs):
            _log.warning("tech.unparsed_pages", skipped=len(docs) - len(pages))
        return detect_tech(pages, homepage_final_url=homepage_final_url, headers=headers)

    def social_contact(self, url: str) -> Contact | None:
        """The one social contact of a homepage that redirected to a social profile (04 4.2).

        The listing's own website points at the profile, so it is ranked as a homepage link
        whose handle is the business name.
        """
        match = parse_social_url(url)
        if match is None:
            return None
        evidence = Evidence(page_url=url, page_kind=PageKind.HOME, is_homepage=True, from_href=True)
        candidate = SocialCandidate(
            platform=match.platform,
            url=match.url,
            handle=match.handle,
            source=SocialSource.ANCHOR,
            evidence=evidence,
        )
        hints = ListingHints(name=match.handle)
        context = RankContext(site_domain=None, input_domain=None, hints=hints)
        ranked = rank_contacts(
            (), (), (candidate,), site=context, threshold=self._threshold, max_per_platform=1
        )
        return ranked[0] if ranked else None

    def _page(self, doc: PageDoc) -> ParsedPage | None:
        with self._lock:
            return self._parsed.get(doc)
