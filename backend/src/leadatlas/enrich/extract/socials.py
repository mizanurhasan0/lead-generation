"""Social profile extraction from one page (04-enrich.md section 6.3)."""

import html
import re
from collections.abc import Iterator

from leadatlas.domain import PageDoc, SocialPlatform
from leadatlas.enrich.extract.credit import is_credit
from leadatlas.enrich.extract.dom import parse_page
from leadatlas.enrich.extract.lists import VENDOR_HANDLES
from leadatlas.enrich.extract.page import ParsedPage
from leadatlas.enrich.extract.social_rules import SocialMatch, parse_social_url
from leadatlas.enrich.extract.social_url import platform_for_host
from leadatlas.enrich.extract.suffix import site_label
from leadatlas.enrich.extract.types import Evidence, SocialCandidate, SocialSource

MAX_RAW_HTML = 1_500_000
MAX_RAW_URL = 200
_RAW_URL = re.compile(r"https?://[^\s\"'<>\\`]{1,201}")
_RAW_HOST = re.compile(r"https?://([^/?#:\s]{1,253})")
_SEPARATORS = re.compile(r"[._-]")
_TWITTER_HANDLE = re.compile(r"@?([A-Za-z0-9_]{1,15})")
_URL_END = re.compile(r"[\"'<>\s]")


def is_vendor_handle(handle: str, label: str | None) -> bool:
    """Return whether ``handle`` is a site-builder or vendor account not owned by this site."""
    bare = _SEPARATORS.sub("", handle.lower())
    if bare not in VENDOR_HANDLES:
        return False
    return not (label and (bare == label or bare in label))


class _Collector:
    def __init__(self, page: ParsedPage) -> None:
        self.page = page
        self.label = site_label(page.url)
        self.found: dict[tuple[str, SocialSource], tuple[SocialMatch, Evidence]] = {}

    def evidence(self, **flags: bool) -> Evidence:
        page = self.page
        return Evidence(page.url, page.page_kind, page.is_homepage, **flags)

    def add(
        self, match: SocialMatch | None, source: SocialSource, evidence: Evidence, needle: str = ""
    ) -> None:
        if match is None or is_vendor_handle(match.handle, self.label):
            return
        evidence = evidence.at(self.page.position_of(needle, match.url))
        key = (match.url, source)
        if key in self.found:
            previous = self.found[key]
            self.found[key] = (previous[0], previous[1].merge(evidence))
        else:
            self.found[key] = (match, evidence)

    def collect(self) -> None:
        page, base = self.page, self.page.url
        for anchor in page.anchors:
            evidence = self.evidence(
                from_href=True, in_footer=anchor.in_footer, in_credit=is_credit(anchor.context)
            )
            match = parse_social_url(anchor.href, base=base)
            self.add(match, SocialSource.ANCHOR, evidence, anchor.href)
        for url in page.jsonld.same_as:
            match = _no_github(parse_social_url(url, base=base))
            self.add(match, SocialSource.JSONLD, self.evidence(in_structured=True), url)
        for link in page.links:
            if "me" in link.rel:
                match = _no_github(parse_social_url(link.href, base=base))
                self.add(match, SocialSource.META, self.evidence(), link.href)
        site = page.meta_content("twitter:site")
        handle = _TWITTER_HANDLE.fullmatch(site.strip()) if site else None
        if handle:
            match = parse_social_url(f"https://x.com/{handle.group(1)}")
            self.add(match, SocialSource.META, self.evidence())
        for url in raw_social_urls(page.html):
            match = _no_github(parse_social_url(url))
            self.add(match, SocialSource.RAW_HTML, self.evidence(), url)


def _no_github(match: SocialMatch | None) -> SocialMatch | None:
    """GitHub is taken from anchors only."""
    return None if match is None or match.platform is SocialPlatform.GITHUB else match


def raw_social_urls(page_html: str) -> Iterator[str]:
    """Yield ``http(s)`` URLs of at most 200 chars on a platform host from the raw HTML."""
    text = page_html[:MAX_RAW_HTML].replace("\\/", "/")
    for match in _RAW_URL.finditer(text):
        url = match.group()
        if len(url) > MAX_RAW_URL:
            continue
        host = _RAW_HOST.match(url)
        if host and platform_for_host(host.group(1)) is not None:
            yield _URL_END.split(html.unescape(url), maxsplit=1)[0]


def socials_from_parsed(page: ParsedPage) -> tuple[SocialCandidate, ...]:
    """Return the social candidates of an already parsed page (see ``extract_socials``)."""
    collector = _Collector(page)
    collector.collect()
    return tuple(
        SocialCandidate(
            platform=match.platform,
            url=match.url,
            handle=match.handle,
            source=source,
            evidence=evidence,
        )
        for (_, source), (match, evidence) in collector.found.items()
    )


def extract_socials(doc: PageDoc) -> tuple[SocialCandidate, ...]:
    """Return canonical business social profiles linked from ``doc``, one per (URL, source).

    Pure and deterministic; social platforms are never fetched.
    """
    return socials_from_parsed(parse_page(doc))
