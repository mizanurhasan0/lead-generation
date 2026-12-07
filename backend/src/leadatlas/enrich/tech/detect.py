"""``detect_tech``: CMS, pixels, mobile friendliness and HTTPS (04-enrich.md section 10)."""

from collections.abc import Sequence
from urllib.parse import urlsplit

from leadatlas.domain import Cms, Pixel, TechProfile
from leadatlas.enrich.extract.page import ParsedPage
from leadatlas.enrich.tech.rules import CMS_RULES, PIXEL_RULES, STRONG, WEAK, CmsRule, PixelRule

MAX_HTML_CHARS = 1_000_000
MIN_CMS_SCORE = 2


def _generators(page: ParsedPage) -> tuple[str, ...]:
    return tuple(tag.content.lower() for tag in page.meta if tag.key == "generator")


def _page_score(rule: CmsRule, page: ParsedPage, html: str) -> int:
    generators = _generators(page)
    meta_keys = {tag.key for tag in page.meta}
    strong = sum(
        any(g.startswith(prefix) for g in generators) for prefix in rule.generator_prefixes
    )
    strong += sum(any(name in g for g in generators) for name in rule.generator_names)
    strong += sum(marker in html for marker in rule.strong_html)
    weak = sum(marker in html for marker in rule.weak_html)
    weak += sum(name in meta_keys for name in rule.weak_meta)
    return STRONG * strong + WEAK * weak


def _header_score(rule: CmsRule, headers: Sequence[tuple[str, str]], cookies: set[str]) -> int:
    hits = sum(name in cookies for name in rule.cookies)
    hits += sum(any(c.startswith(p) for c in cookies) for p in rule.cookie_prefixes)
    hits += sum(
        any(key == name and needle in value.lower() for key, value in headers)
        for name, needle in rule.headers
    )
    return WEAK * hits


def _cookie_names(headers: Sequence[tuple[str, str]]) -> set[str]:
    return {
        value.split("=", 1)[0].strip()
        for key, value in headers
        if key == "set-cookie" and "=" in value
    }


def _detect_cms(
    pages: Sequence[ParsedPage], headers: Sequence[tuple[str, str]], cookies: set[str]
) -> Cms | None:
    best: tuple[int, Cms] | None = None
    for rule in CMS_RULES:
        total = _header_score(rule, headers, cookies)
        total += sum(_page_score(rule, page, page.html[:MAX_HTML_CHARS]) for page in pages)
        if total >= MIN_CMS_SCORE and (best is None or total > best[0]):
            best = (total, rule.cms)
    return best[1] if best else None


def _has_pixel(rule: PixelRule, html: str, cookies: set[str]) -> bool:
    return (
        any(marker in html for marker in rule.html)
        or any(pattern.search(html) for pattern in rule.patterns)
        or any(name in cookies for name in rule.cookies)
    )


def _detect_pixels(pages: Sequence[ParsedPage], cookies: set[str]) -> frozenset[Pixel]:
    found = {rule.pixel for rule in PIXEL_RULES if _has_pixel(rule, "", cookies)}
    for page in pages:
        html = page.html[:MAX_HTML_CHARS]
        found |= {rule.pixel for rule in PIXEL_RULES if _has_pixel(rule, html, set())}
    return frozenset(found)


def _mobile_friendly(pages: Sequence[ParsedPage]) -> bool | None:
    home = next((page for page in pages if page.is_homepage), None)
    if home is None:
        return None
    viewports = (tag.content.lower() for tag in home.meta if tag.key == "viewport")
    return any("width=device-width" in content.replace(" ", "") for content in viewports)


def _https(homepage_final_url: str | None) -> bool | None:
    if homepage_final_url is None:
        return None
    return urlsplit(homepage_final_url).scheme.lower() == "https"


def detect_tech(
    pages: Sequence[ParsedPage],
    *,
    homepage_final_url: str | None,
    headers: Sequence[tuple[str, str]] = (),
) -> TechProfile:
    """Detect the CMS, installed pixels, mobile friendliness and HTTPS of a crawled site.

    ``pages`` are every crawled page (the homepage flagged ``is_homepage``); ``headers`` are
    lower-case allow-listed response headers. The CMS with the highest summed score of at
    least 2 wins (ties by table order); no signature gives ``cms=None``. Pure.
    """
    normalised = tuple((key.lower(), value) for key, value in headers)
    cookies = _cookie_names(normalised)
    return TechProfile(
        cms=_detect_cms(pages, normalised, cookies),
        pixels=_detect_pixels(pages, cookies),
        mobile_friendly=_mobile_friendly(pages),
        https=_https(homepage_final_url),
    )
