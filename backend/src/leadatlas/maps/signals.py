"""Block signals: pure classification of HTTP answers and browser pages (02-maps.md section 8).

Text markers are applied only to bodies that do not start with the anti-JSON prefix, so business
text inside a payload can never look like a block, and on a Maps document (a browser page whose
body lists businesses) only to its ``<title>`` (decision (c)). Only the first 200,000 characters
are scanned. Nothing here raises; ``detail`` codes are machine strings, never page content.
"""

from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

from leadatlas.domain import BlockKind, BlockSignal, Clock, FormatChanged
from leadatlas.maps.parser_payload import decode_payload
from leadatlas.maps.parser_types import ParserLimits, PayloadKind, dig
from leadatlas.maps.paths import SEARCH_RECORDS
from leadatlas.maps.transport import TransportResponse
from leadatlas.maps.tuning import BLOCK_SCAN_CHARS, CLEAN_EMPTY_MAX_CHARS, SIGNAL_DETAIL_MAX_CHARS
from leadatlas.maps.urls import is_consent_host, is_maps_document

ANTI_JSON_PREFIX = ")]}'"
CAPTCHA_MARKERS = ("g-recaptcha", "recaptcha/api.js", "recaptcha/enterprise", 'id="captcha-form"')
"""A conservative superset; exact block markup is UNVERIFIED (never provoked, 02 §8.1)."""
UNUSUAL_TRAFFIC_MARKER: tuple[str, ...] = ("unusual traffic",)
UNUSUAL_TRAFFIC_SENTENCES = (
    "detected unusual traffic",
    "unusual traffic detected",
    "unusual traffic from your computer network",
)
"""On a Maps document's title only a block sentence counts, never the bare phrase (UNVERIFIED
wording, a conservative superset)."""
MAPS_TITLE_SUFFIX = " - google maps"
"""Titles of Maps search and place pages; they name a query or a business, never a block."""
SORRY_PATH_PREFIX = "/sorry/"
CONSENT_FORM_MARKER = "consent.google"
STATUS_TOO_MANY = 429
STATUS_FORBIDDEN = 403
STATUS_OK = 200
_LEADING = "﻿ \t\r\n"


@dataclass(frozen=True, slots=True)
class Verdict:
    """A classified refusal: the kind and a short machine ``detail``."""

    kind: BlockKind
    detail: str


def is_prefixed(body: str) -> bool:
    """Whether ``body`` starts (after a BOM and whitespace) with the anti-JSON prefix."""
    return body.lstrip(_LEADING).startswith(ANTI_JSON_PREFIX)


def _markers(
    url: str,
    location: str | None,
    text: str | None,
    traffic_markers: tuple[str, ...] = UNUSUAL_TRAFFIC_MARKER,
) -> Verdict | None:
    """Rules 1 and 2 of 02 §8.1, shared by HTTP answers and pages."""
    head = None if text is None else text[:BLOCK_SCAN_CHARS]
    lowered = None if head is None else head.lower()
    if lowered is not None and any(marker in lowered for marker in CAPTCHA_MARKERS):
        return Verdict(BlockKind.CAPTCHA, "captcha_marker")
    for candidate in (url, location):
        if candidate is not None and urlsplit(candidate).path.startswith(SORRY_PATH_PREFIX):
            return Verdict(BlockKind.UNUSUAL_TRAFFIC, "sorry_path")
    if lowered is not None and any(marker in lowered for marker in traffic_markers):
        return Verdict(BlockKind.UNUSUAL_TRAFFIC, "unusual_traffic_text")
    return None


def _consent(url: str, location: str | None, text: str | None) -> Verdict | None:
    if any(c is not None and is_consent_host(c) for c in (url, location)):
        return Verdict(BlockKind.CONSENT_WALL, "consent_redirect")
    if text is not None and has_consent_form(text):
        return Verdict(BlockKind.CONSENT_WALL, "consent_form")
    return None


def has_consent_form(html: str) -> bool:
    """Whether an HTML text holds a form posting to ``consent.google`` (bounded scan)."""
    lowered = html[:BLOCK_SCAN_CHARS].lower()
    start = lowered.find("<form")
    while start != -1:
        end = lowered.find(">", start)
        if end == -1:
            return False
        if CONSENT_FORM_MARKER in lowered[start:end]:
            return True
        start = lowered.find("<form", end)
    return False


def _status(status: int | None) -> Verdict | None:
    if status == STATUS_TOO_MANY:
        return Verdict(BlockKind.HTTP_429, "status_429")
    if status == STATUS_FORBIDDEN:
        return Verdict(BlockKind.HTTP_403, "status_403")
    return None


def classify_http(resp: TransportResponse) -> Verdict | None:
    """First matching row of 02 §8.1, or ``None`` for a 200 answer with a prefixed payload."""
    prefixed = is_prefixed(resp.body)
    text = None if prefixed else resp.body
    found = _markers(resp.final_url, resp.location, text) or _status(resp.status)
    found = found or _consent(resp.final_url, resp.location, text)
    if found is not None:
        return found
    if is_server_error(resp.status):
        return Verdict(BlockKind.HTTP_5XX, "status_5xx")
    if resp.status == STATUS_OK and prefixed:
        return None
    if resp.status == STATUS_OK:
        return Verdict(BlockKind.BOT_WALL, "not_json")
    return Verdict(BlockKind.BOT_WALL, f"status_{resp.status}")


def title_text(html: str) -> str | None:
    """The text of the document's first ``<title>`` (bounded scan), or ``None`` without one."""
    lowered = html[:BLOCK_SCAN_CHARS].lower()
    start = lowered.find("<title")
    if start == -1:
        return None
    opened = lowered.find(">", start)
    if opened == -1:
        return None
    closed = lowered.find("</title>", opened)
    if closed == -1:
        return None
    return html[opened + 1 : closed]


def classify_page(url: str, html_head: str | None, status: int | None) -> Verdict | None:
    """Rules 1, 2 and 5 on the page URL and HTML, rules 3, 4 and 6 on the document status.

    On a Maps document the text markers of rules 1 and 2 apply to the ``<title>`` only
    (decision (c), decisions-phase1 W2-4): the document's body lists businesses, and a
    business may be called "Unusual Traffic Bar & Grill". The ``/sorry/`` URL, the document
    status and the consent form (rule 5) are checked on every document.
    """
    text, marker = html_head, UNUSUAL_TRAFFIC_MARKER
    if html_head is not None and is_maps_document(url):
        text, marker = _block_title(html_head), UNUSUAL_TRAFFIC_SENTENCES
    found = _markers(url, None, text, marker) or _status(status)
    found = found or _consent(url, None, html_head)
    if found is None and status is not None and is_server_error(status):
        return Verdict(BlockKind.HTTP_5XX, "status_5xx")
    return found


def _block_title(html: str) -> str | None:
    """The title of a Maps document when it could be a block page's; a regular Maps title
    (``<query or business> - Google Maps``) is ``None``: it is scraped text, never a marker."""
    title = title_text(html)
    if title is None or " ".join(title.split()).lower().endswith(MAPS_TITLE_SUFFIX):
        return None
    return title


def is_server_error(status: int) -> bool:
    """Whether ``status`` is 500..599."""
    return 500 <= status <= 599  # noqa: PLR2004  # the 5xx class is the definition


class EmptyShape(StrEnum):
    """Verdict on a page 0 without records (02 §8.4)."""

    CLEAN = "clean"
    ANOMALY = "unrecognised_empty_shape"


def empty_shape(body: str, limits: ParserLimits) -> EmptyShape:
    """``CLEAN`` for a small decodable list whose record container is ``null``, else ``ANOMALY``.

    Bodies of 100,000 chars or more never get here: the parser raises ``FormatChanged`` first.
    """
    if len(body) > CLEAN_EMPTY_MAX_CHARS:
        return EmptyShape.ANOMALY
    try:
        root = decode_payload(body, PayloadKind.SEARCH, limits).root
    except FormatChanged:
        return EmptyShape.ANOMALY
    if isinstance(root, list) and dig(root, SEARCH_RECORDS) is None:
        return EmptyShape.CLEAN
    return EmptyShape.ANOMALY


def make_signal(kind: BlockKind, target: str, detail: str | None, clock: Clock) -> BlockSignal:
    """A ``BlockSignal`` observed now; ``detail`` is cut to 200 characters."""
    short = None if detail is None else detail[:SIGNAL_DETAIL_MAX_CHARS]
    return BlockSignal(kind=kind, target=target, detail=short, observed_at=clock.now())
