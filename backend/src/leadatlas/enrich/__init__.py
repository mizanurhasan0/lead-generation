"""Website enrichment (04-enrich.md): safe fetch, rendering, crawl policy and the site crawler.

The public API is the one 04 section 12 lists. ``PageAnalyzer``, ``PageFindings`` and
``SiteContext`` are the seam the crawler is written against; the production adapter over the
extractors, ranking and tech detection (``jobs/page_analyzer.py``) is built in ``bootstrap``.
"""

from leadatlas.enrich.crawl.analysis import PageAnalyzer, PageFindings, SiteContext
from leadatlas.enrich.crawl.classify import DefaultWebsiteClassifier
from leadatlas.enrich.crawl.crawler import DefaultSiteCrawler
from leadatlas.enrich.extract import extract_emails, extract_phones, extract_socials
from leadatlas.enrich.fetch.fetcher import HttpSafeFetcher
from leadatlas.enrich.fetch.urls import registrable_domain
from leadatlas.enrich.render.renderer import PlaywrightPageRenderer
from leadatlas.enrich.tech import detect_tech
from leadatlas.enrich.verify import (
    DefaultMailCheckApplier,
    DnsDomainVerifier,
    LibPhoneNormalizer,
    apply_mail_checks,
)

__all__ = [
    "DefaultMailCheckApplier",
    "DefaultSiteCrawler",
    "DefaultWebsiteClassifier",
    "DnsDomainVerifier",
    "HttpSafeFetcher",
    "LibPhoneNormalizer",
    "PageAnalyzer",
    "PageFindings",
    "PlaywrightPageRenderer",
    "SiteContext",
    "apply_mail_checks",
    "detect_tech",
    "extract_emails",
    "extract_phones",
    "extract_socials",
    "registrable_domain",
]
