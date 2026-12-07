"""Bot-wall and client-rendered page detection (04-enrich.md section 2).

The marker table is a module constant expected to need tuning; every change needs a fixture
in ``tests/fixtures/sites/``. Detection only reads; nothing here interacts with a challenge.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from leadatlas.domain import FailureCause
from leadatlas.enrich.fetch.htmlinfo import PageInfo, scan_html

MARKER_SCAN_CHARS = 50_000
SMALL_PAGE_CHARS = 50_000
SMALL_PAGE_TEXT = 1_000
HTTP_FORBIDDEN = 403
HTTP_TOO_MANY = 429
HTTP_UNAVAILABLE = 503
GENERIC = "generic"
_TITLE = re.compile(r"<title[^>]{0,200}>([^<]{0,300})</title", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Marker:
    """One signal: a body substring, or a header (``header`` set) whose value contains ``text``."""

    text: str
    strong: bool = False
    ci: bool = False
    header: str | None = None
    in_title: bool = False


def _s(text: str) -> Marker:
    return Marker(text, strong=True)


def _w(text: str, *, ci: bool = False) -> Marker:
    return Marker(text, ci=ci)


def _h(name: str, contains: str = "") -> Marker:
    return Marker(contains, header=name)


MARKERS: tuple[tuple[str, tuple[Marker, ...]], ...] = (
    ("cloudflare", (
        _s("<title>Just a moment...</title>"), _s("_cf_chl_opt"),
        _s("/cdn-cgi/challenge-platform/"),
        _s("cf-browser-verification"), _s('id="challenge-form"'), _s("challenge-error-text"),
        _s("<title>Attention Required! | Cloudflare</title>"), _s("cf-error-details"),
        _w("challenges.cloudflare.com"), _w("cf-turnstile"),
        _w("Checking your browser before accessing"),
        _w("Enable JavaScript and cookies to continue"), _w("Sorry, you have been blocked"),
        _w("Ray ID:"), _h("server", "cloudflare"),
    )),
    ("perimeterx", (
        _s("Press & Hold to confirm you are"), _s("px-captcha"), _s("_pxAppId"),
        _s("captcha.px-cdn.net"),
        _w("Access to this page has been denied"), _w("perimeterx", ci=True),
    )),
    ("incapsula", (
        _s("_Incapsula_Resource"), _s("Incapsula incident ID"), _w("Request unsuccessful."),
        _w("visid_incap_"), _h("x-iinfo"), _h("x-cdn", "incapsula"), _h("x-cdn", "imperva"),
    )),
    ("akamai", (
        _s("sec-if-cpt-container"), _s("/_sec/cp_challenge/"), _s("errors.edgesuite.net"),
        _w("<title>Access Denied</title>"), _w("You don't have permission to access"),
        _w("Reference #"), _h("server", "akamaighost"),
    )),
    ("datadome", (
        _s("captcha-delivery.com"), _s("var dd={"), _h("x-datadome"), _h("x-dd-b"),
        _w("datadome", ci=True),
    )),
    (GENERIC, (
        _w("g-recaptcha"), _w("h-captcha"), _w("hcaptcha.com/1/api.js"),
        _w("verify you are human", ci=True), _w("are you a robot", ci=True),
        _w("unusual traffic", ci=True), _w("Pardon Our Interruption"),
        Marker("captcha", ci=True, in_title=True),
    )),
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class BotWall:
    """A refusal: ``detail`` is the ``blocked: ...`` result text, ``cause`` the breaker cause."""

    vendor: str
    cause: FailureCause
    detail: str


@dataclass(frozen=True, slots=True)
class _Hit:
    vendor: str
    marker: Marker


def _matches(
    marker: Marker, head: str, lower_head: str, title: str, headers: Mapping[str, str]
) -> bool:
    if marker.header is not None:
        value = headers.get(marker.header)
        return value is not None and marker.text in value.lower()
    if marker.in_title:
        return marker.text in title
    return (marker.text.lower() in lower_head) if marker.ci else (marker.text in head)


def find_markers(html: str, headers: Mapping[str, str]) -> list[_Hit]:
    """Return every matched marker, at most one hit per distinct marker."""
    head = html[:MARKER_SCAN_CHARS]
    lower_head = head.lower()
    title_match = _TITLE.search(head)
    title = title_match.group(1).lower() if title_match else ""
    lowered = {k.lower(): v for k, v in headers.items()}
    return [
        _Hit(vendor, marker)
        for vendor, markers in MARKERS
        for marker in markers
        if _matches(marker, head, lower_head, title, lowered)
    ]


def _winner(hits: list[_Hit]) -> str:
    counts: dict[str, int] = {}
    for hit in hits:
        counts[hit.vendor] = counts.get(hit.vendor, 0) + 1
    order = [vendor for vendor, _ in MARKERS]
    return max(counts, key=lambda v: (counts[v], -order.index(v)))


def _wall(vendor: str) -> BotWall:
    cause = FailureCause.CAPTCHA if vendor == GENERIC else FailureCause.BOT_WALL
    return BotWall(vendor, cause, f"blocked: {vendor} challenge")


def detect_bot_wall(  # noqa: PLR0911 - one return per decision rule of 2.1
    http_status: int | None, headers: Mapping[str, str], html: str
) -> BotWall | None:
    """Apply the decision of 2.1 (first match wins); ``None`` when the page is not a refusal."""
    lowered = {k.lower(): v for k, v in headers.items()}
    if lowered.get("cf-mitigated", "").strip().lower() == "challenge":
        return _wall("cloudflare")
    hits = find_markers(html, lowered)
    if http_status == HTTP_TOO_MANY:
        return BotWall("http", FailureCause.HTTP_429, "blocked: http 429")
    if http_status == HTTP_FORBIDDEN:
        vendor_hits = [h for h in hits if h.vendor != GENERIC]
        if vendor_hits:
            return _wall(_winner(vendor_hits))
        return BotWall("http", FailureCause.HTTP_403, "blocked: http 403")
    strong = sum(1 for h in hits if h.marker.strong)
    if http_status == HTTP_UNAVAILABLE:
        return _wall(_winner(hits)) if strong >= 1 or len(hits) >= 2 else None  # noqa: PLR2004
    if not hits or not _is_small(html):
        return None
    weak = len(hits) - strong
    if (len(hits) >= 2 and strong >= 1) or weak >= 3:  # noqa: PLR2004 - thresholds of 2.1 rule 4
        return _wall(_winner(hits))
    return None


def _is_small(html: str) -> bool:
    return len(html) < SMALL_PAGE_CHARS and len(scan_html(html).text) < SMALL_PAGE_TEXT


# ---------------------------------------------------------------- 2.2 client-side rendering

SHELL_MAX_HTML = 5_000
SHELL_MAX_LINKS = 5
THIN_TEXT = 200
EMPTY_BIG_HTML = 20_000
EMPTY_MAX_LINKS = 3
EMPTY_TINY_HTML = 500
_APP_MOUNTS = (
    'id="root"',
    'id="__next"',
    'id="app"',
    'id="__nuxt"',
    "data-reactroot",
    "ng-app",
    "<app-root",
)
_NOSCRIPT_PHRASES = (
    "enable javascript", "javascript aktivieren", "activer javascript", "habilitar javascript",
    "attiva javascript", "ativar javascript",
)  # fmt: skip


def detect_csr(html: str, page: PageInfo) -> str | None:
    """Return ``shell``, ``noscript`` or ``empty`` when the page needs a browser, else ``None``."""
    links = len(page.anchors)
    text = len(page.text)
    if (
        len(html) < SHELL_MAX_HTML
        and links < SHELL_MAX_LINKS
        and any(m in html for m in _APP_MOUNTS)
    ):
        return "shell"
    noscript = page.noscript_text.lower()
    if text < THIN_TEXT and any(p in noscript for p in _NOSCRIPT_PHRASES):
        return "noscript"
    if text < THIN_TEXT and (
        len(html) > EMPTY_BIG_HTML
        or (page.script_count > 0 and links < EMPTY_MAX_LINKS)
        or len(html) < EMPTY_TINY_HTML
    ):
        return "empty"
    return None
