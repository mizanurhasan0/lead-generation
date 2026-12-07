"""The seam between the crawler (T1.3) and the extractors, ranking and tech rules (T1.4).

``DefaultSiteCrawler`` receives a ``PageAnalyzer`` by constructor injection. The production
adapter wraps ``enrich.extract`` (04 section 6), ``enrich.rank`` (section 7) and
``enrich.tech`` (section 10); tests use stubs. ``PageFindings`` is opaque to the crawler: it only
stores what ``extract`` returns and hands it back to ``rank`` and ``contact_keys``.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from leadatlas.domain import Contact, FetchResult, ListingHints, PageDoc, TechProfile

type PageFindings = object
"""Whatever the analyzer extracted from one page (candidates of every kind)."""


@dataclass(frozen=True, slots=True)
class SiteContext:
    """What ranking knows about the site (04 section 7)."""

    site_domain: str
    input_domain: str
    hints: ListingHints
    regions: tuple[str, ...]


class PageAnalyzer(Protocol):
    """Extraction, ranking and tech detection, as the crawler calls them."""

    def extract(self, doc: PageDoc, *, regions: tuple[str, ...]) -> PageFindings:
        """Return every candidate on one page (04 section 6); pure and deterministic."""

    def contact_keys(self, findings: PageFindings) -> frozenset[str]:
        """Return the distinct contact values in ``findings`` (for the DEEP no-progress exit)."""

    def rank(
        self, findings: Sequence[PageFindings], *, site: SiteContext, threshold: float
    ) -> tuple[Contact, ...]:
        """Aggregate, score and order the contacts of the whole crawl (04 section 7)."""

    def detect_tech(
        self,
        docs: Sequence[PageDoc],
        *,
        homepage_final_url: str | None,
        headers: Sequence[tuple[str, str]],
    ) -> TechProfile:
        """Detect the CMS, pixels and basics over the crawled pages (04 section 10)."""

    def social_contact(self, url: str) -> Contact | None:
        """Return the social contact for a homepage that redirected to a social profile (4.2)."""


@runtime_checkable
class TextFetcher(Protocol):
    """Fetches robots.txt with the fetcher's safety rules (``HttpSafeFetcher.fetch_text``)."""

    async def fetch_text(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        """Fetch a plain-text file; the text is returned in ``html``."""


@runtime_checkable
class GuardedFetcher(Protocol):
    """A fetcher that lets the crawler refuse redirect hops (``HttpSafeFetcher.fetch_guarded``)."""

    async def fetch_guarded(
        self,
        url: str,
        *,
        timeout_s: float,
        max_bytes: int,
        hop_check: Callable[[str], Awaitable[str | None]],
    ) -> FetchResult:
        """Fetch ``url``; ``hop_check`` returns an error text to refuse a redirect hop."""
