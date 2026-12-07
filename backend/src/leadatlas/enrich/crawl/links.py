"""Link extraction, keyword buckets, scoring and skip rules (04-enrich.md sections 4.5, 4.6)."""

import re
import unicodedata
from dataclasses import dataclass
from itertools import pairwise
from urllib.parse import unquote, urljoin, urlsplit

from leadatlas.domain import PageKind
from leadatlas.enrich.crawl.dedup import dedup_key
from leadatlas.enrich.crawl.lists import KEYWORDS
from leadatlas.enrich.fetch.htmlinfo import Anchor, PageInfo, collapse
from leadatlas.enrich.fetch.urls import registrable_domain

OTHER_BUCKET = 10
FOOTER_BONUS = 20
NAV_BONUS = 10
DEPTH_PENALTY = 10
MAX_SEGMENT_TOKENS = 4
EXAMINED_SEGMENTS = 3
MAX_LABEL_CHARS = 30
MAX_LABEL_WORDS = 4
MAX_QUERY_PARAMS = 3
MAX_SEGMENTS = 6
MAX_URL_CHARS = 200
_EXTENSIONS = (".html", ".htm", ".php", ".aspx", ".jsp")
_TOKEN_SPLIT = re.compile(r"[-_.]+")
_LABEL_SPLIT = re.compile(r"[\s\-]+")
_LABEL_TRIM = " .,:;!?()[]{}|/\\\"'<>*\u00ab\u00bb\u201c\u201d\u2018\u2019\u00b7\u2022\u2192\u203a"
ASSET_EXTENSIONS = frozenset({
    "png", "jpg", "jpeg", "gif", "svg", "webp", "avif", "bmp", "ico", "tif", "tiff", "css",
    "js", "mjs", "map", "json", "xml", "rss", "atom", "pdf", "doc", "docx", "xls", "xlsx",
    "ppt", "pptx", "zip", "rar", "7z", "gz", "tar", "mp3", "mp4", "m4a", "m4v", "mov", "avi",
    "wmv", "webm", "ogg", "wav", "woff", "woff2", "ttf", "eot", "otf", "apk", "exe", "dmg",
    "ics", "vcf",
})  # fmt: skip
SKIPPED_SEGMENTS = frozenset({
    "login", "signin", "sign-in", "logout", "register", "signup", "sign-up", "account",
    "my-account", "wp-admin", "wp-login.php", "admin", "cart", "basket", "checkout",
    "wishlist", "search", "tag", "tags", "category", "categories", "author", "feed", "rss",
    "cdn-cgi",
})  # fmt: skip
SKIPPED_QUERY_NAMES = frozenset({
    "s", "q", "search", "page", "p", "paged", "replytocom", "add-to-cart", "orderby", "filter",
    "sort",
})  # fmt: skip
_YEAR = re.compile(r"(19|20)\d\d")
_MONTH = re.compile(r"(0?[1-9]|1[0-2])")


@dataclass(frozen=True, slots=True)
class Link:
    """A crawlable in-scope link with its score."""

    url: str
    key: str
    bucket: int
    kind: PageKind
    score: int
    depth: int
    probe: bool = False


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def _segment_tokens(segment: str) -> list[str]:
    text = _fold(unquote(segment))
    for ext in _EXTENSIONS:
        if text.endswith(ext):
            text = text[: -len(ext)]
            break
    return [t for t in _TOKEN_SPLIT.split(text) if t]


def _contains_run(tokens: list[str], run: tuple[str, ...]) -> bool:
    width = len(run)
    return any(tuple(tokens[i : i + width]) == run for i in range(len(tokens) - width + 1))


def _best(tokens: list[str]) -> tuple[int, PageKind]:
    best = (OTHER_BUCKET, PageKind.OTHER)
    if not tokens or len(tokens) > MAX_SEGMENT_TOKENS:
        return best
    for keyword in KEYWORDS:
        if keyword.bucket > best[0] and _contains_run(tokens, keyword.tokens):
            best = (keyword.bucket, keyword.kind)
    return best


def _label_tokens(label: str) -> list[str]:
    text = _fold(collapse(label))
    if not text or len(text) > MAX_LABEL_CHARS or len(text.split()) > MAX_LABEL_WORDS:
        return []
    return [t for raw in _LABEL_SPLIT.split(text) if (t := raw.strip(_LABEL_TRIM))]


def classify_link(url: str, label: str = "") -> tuple[int, PageKind]:
    """Return the highest bucket matched by the last three path segments or the anchor label."""
    segments = [s for s in urlsplit(url).path.split("/") if s][-EXAMINED_SEGMENTS:]
    candidates = [_best(_segment_tokens(s)) for s in segments]
    candidates.append(_best(_label_tokens(label)))
    return max(candidates, key=lambda c: c[0])


def skip_reason(href: str, anchor: Anchor | None = None) -> str | None:
    """Return why a raw ``href`` is never followed (scheme, fragment, download), or ``None``."""
    text = href.strip()
    if not text or text.startswith("#"):
        return "fragment"
    if anchor is not None and anchor.download:
        return "download"
    scheme = text.split(":", 1)[0].lower() if ":" in text.split("/", 1)[0] else ""
    if scheme and scheme not in {"http", "https"}:
        return "scheme"
    return None


def url_skip_reason(url: str) -> str | None:
    """Return why a resolved URL is skipped (assets, accounts, archives, traps), or ``None``."""
    if len(url) > MAX_URL_CHARS:
        return "trap"
    parts = urlsplit(url)
    segments = [unquote(s).lower() for s in parts.path.split("/") if s]
    query = [p.split("=", 1)[0].lower() for p in parts.query.split("&") if p]
    if len(segments) > MAX_SEGMENTS or len(query) > MAX_QUERY_PARAMS:
        return "trap"
    if segments and "." in segments[-1] and segments[-1].rsplit(".", 1)[1] in ASSET_EXTENSIONS:
        return "asset"
    if any(s in SKIPPED_SEGMENTS for s in segments) or any(q in SKIPPED_QUERY_NAMES for q in query):
        return "account or search"
    for first, second in pairwise(segments):
        if (first == "page" and second.isdigit()) or (
            _YEAR.fullmatch(first) and _MONTH.fullmatch(second)
        ):
            return "archive"
    return None


def _base(info: PageInfo, page_url: str, site_domain: str) -> str:
    if info.base_href:
        base = urljoin(page_url, info.base_href)
        if base.startswith(("http://", "https://")) and registrable_domain(base) == site_domain:
            return base
    return page_url


def extract_links(info: PageInfo, page_url: str, site_domain: str, depth: int) -> list[Link]:
    """Return in-scope, non-skipped links of one page in document order.

    A URL linked several times keeps its first position and its best score.
    """
    base = _base(info, page_url, site_domain)
    links: dict[str, Link] = {}
    for anchor in info.anchors:
        if skip_reason(anchor.href, anchor) is not None:
            continue
        url = urljoin(base, anchor.href.strip()).split("#", 1)[0]
        if not url.startswith(("http://", "https://")) or url_skip_reason(url) is not None:
            continue
        if registrable_domain(url) != site_domain:
            continue
        key = dedup_key(url)
        bucket, kind = classify_link(url, anchor.label)
        bonus = FOOTER_BONUS * anchor.in_footer + NAV_BONUS * anchor.in_nav
        score = bucket + bonus - DEPTH_PENALTY * (depth - 1)
        known = links.get(key)
        if known is None or score > known.score:
            first_url = url if known is None else known.url
            links[key] = Link(first_url, key, bucket, kind, score, depth)
    return list(links.values())
