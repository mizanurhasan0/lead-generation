"""Small builders shared by the extractor and ranking tests."""

from leadatlas.domain import PageDoc, PageKind
from leadatlas.enrich.extract.types import Evidence

SITE = "https://rahimmotors.com.bd/"


def page(
    body: str,
    *,
    url: str = SITE,
    kind: PageKind = PageKind.HOME,
    head: str = "",
) -> PageDoc:
    """Wrap ``body`` in a minimal HTML document."""
    html = f"<!doctype html><html><head>{head}</head><body>{body}</body></html>"
    return PageDoc(url=url, html=html, is_homepage=kind is PageKind.HOME, page_kind=kind)


def evidence(url: str = SITE, kind: PageKind = PageKind.HOME, **flags: bool) -> Evidence:
    """Evidence on ``url`` with the given boolean flags."""
    return Evidence(page_url=url, page_kind=kind, is_homepage=kind is PageKind.HOME, **flags)
