"""Enrichment, scoring and export ports (01-contracts.md sections 4.4 and 4.5)."""

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import BinaryIO, Protocol

from leadatlas.domain.enums import (
    EnrichMode,
    ExportFormat,
    ExportProfile,
    WebsiteKind,
)
from leadatlas.domain.models import (
    FetchResult,
    LeadScore,
    LeadView,
    ListingHints,
    MailCheck,
    PhoneNumber,
    ScoreProfile,
    WebsiteProfile,
)

# ---------------------------------------------------------------- 4.4 enrichment


class SafeFetcher(Protocol):
    """Fetches untrusted URLs with SSRF protection (``enrich``)."""

    async def fetch(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        """Fetch ``url``; failures are reported in the result's ``status``."""


class PageRenderer(Protocol):
    """Renders a page in a real browser (``enrich``)."""

    async def render(self, url: str, *, timeout_s: float) -> FetchResult:
        """Render ``url``; failures are reported in the result's ``status``."""


class SiteCrawler(Protocol):
    """Crawls one business website (``enrich``)."""

    async def crawl(
        self, website_url: str, hints: ListingHints, mode: EnrichMode
    ) -> WebsiteProfile:
        """Crawl the site behind ``website_url`` as deeply as ``mode`` allows."""


class DomainVerifier(Protocol):
    """Checks whether a domain can receive mail (``enrich``)."""

    async def check_mail_domain(self, domain: str) -> MailCheck:
        """Check the mail setup of ``domain`` and identify its mail host when known."""


class MailCheckApplier(Protocol):
    """Folds mail-domain checks into a profile (``enrich``, pure; 04-enrich.md 11.3)."""

    def apply(self, profile: WebsiteProfile, checks: Mapping[str, MailCheck]) -> WebsiteProfile:
        """Return ``profile`` with ``MX_OK``/``MX_FAIL`` flags and ``email_host`` from ``checks``.

        A check that did not succeed adds no flag.
        """


class WebsiteClassifier(Protocol):
    """Classifies listing website links (``enrich``, pure; 04-enrich.md 11.4)."""

    def classify(self, url: str | None) -> WebsiteKind:
        """Return the kind of the listing's website link."""

    def registrable_domain(self, url_or_host: str) -> str | None:
        """Return the registrable domain, computed like ``WebsiteProfile.domain``."""


class PhoneNormalizer(Protocol):
    """Normalizes raw phone text (``enrich``, pure)."""

    def normalize(self, raw: str, default_region: str | None) -> PhoneNumber | None:
        """Return the normalized number, or ``None`` when ``raw`` is not a phone number."""


# ---------------------------------------------------------------- 4.5 scoring, export


class Scorer(Protocol):
    """Scores leads (``scoring``, pure)."""

    def score(self, lead: LeadView, profile: str) -> LeadScore:
        """Score ``lead`` under the named ``profile``; an unknown name raises ``InvalidInput``."""

    def profile_names(self) -> tuple[str, ...]:
        """Return the names of every profile this scorer knows."""

    def with_custom(self, profiles: Sequence[ScoreProfile]) -> "Scorer":
        """Return a new scorer that also knows the validated custom ``profiles``."""


class Exporter(Protocol):
    """Writes leads to a file (``export``)."""

    async def export(
        self,
        leads: AsyncIterator[LeadView],
        *,
        fmt: ExportFormat,
        profile: ExportProfile,
        dest: BinaryIO,
    ) -> int:
        """Write ``leads`` to ``dest`` and return the number of rows written."""
