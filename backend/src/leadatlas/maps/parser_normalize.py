"""Normalizers used by the path table (02-maps.md sections 1.4 and 2.6).

A normalizer turns one raw JSON value into a typed value or ``None``; it never raises
on a wrong type. Positions inside nested values are passed in by the path table, so no
index literal lives here.
"""

import re
import unicodedata
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit, urlunsplit

from leadatlas.domain import GeoPoint
from leadatlas.maps.parser_hosts import is_google_or_ad_host
from leadatlas.maps.parser_types import RecordCtx, dig
from leadatlas.maps.parser_validators import (
    MAX_LAT,
    MAX_LNG,
    MAX_URL_CHARS,
    is_number,
    split_http_url,
)

type Norm[T] = Callable[[object, RecordCtx], T | None]

_BARE_HOST = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(/\S*)?$")
_REDIRECT_KEYS = ("q", "url")
_TEL_PREFIX = "tel:"
_COUNT_TEXT_MAX_CHARS = 40
_RATING_DECIMALS = 1


def clean_text(raw: object, max_chars: int, *, truncate: bool = False) -> str | None:
    """NFC, collapse whitespace, trim; ``None`` for non-strings, empties and overlong text."""
    if not isinstance(raw, str):
        return None
    if len(raw) > max_chars and not truncate:
        return None
    # Truncating fields are cut before normalising so the work stays bounded.
    source = raw[: max_chars * 4] if truncate else raw
    value = " ".join(unicodedata.normalize("NFC", source).split())
    if truncate:
        value = value[:max_chars].rstrip()
    if not value or len(value) > max_chars:
        return None
    return value


def text(max_chars: int, *, truncate: bool = False) -> Norm[str]:
    """Normalizer for plain text fields."""

    def normalize(raw: object, _ctx: RecordCtx) -> str | None:
        return clean_text(raw, max_chars, truncate=truncate)

    return normalize


def lower_text(max_chars: int) -> Norm[str]:
    """Text, lower-cased (ids in hex form)."""

    def normalize(raw: object, _ctx: RecordCtx) -> str | None:
        value = clean_text(raw, max_chars)
        return None if value is None else value.lower()

    return normalize


def upper_text(max_chars: int) -> Norm[str]:
    """Text, upper-cased (country codes)."""

    def normalize(raw: object, _ctx: RecordCtx) -> str | None:
        value = clean_text(raw, max_chars)
        return None if value is None else value.upper()

    return normalize


def address_text(max_chars: int, *, max_lines: int) -> Norm[str]:
    """Address text with a leading ``"<name>, "`` removed, or address lines joined by ", ".

    ``None`` when nothing but the business name is left.
    """

    def normalize(raw: object, ctx: RecordCtx) -> str | None:
        if isinstance(raw, list):
            lines = raw[:max_lines]
            joinable = all(isinstance(line, str) for line in lines)
            raw = ", ".join(str(line) for line in lines) if joinable else None
        value = clean_text(raw, max_chars)
        if value is None or ctx.name is None:
            return value
        prefix = f"{ctx.name}, "
        if value.startswith(prefix):
            value = value[len(prefix) :].strip()
        return None if not value or value == ctx.name else value

    return normalize


def phone_text(max_chars: int) -> Norm[str]:
    """Phone as displayed; a ``tel:`` URI prefix is removed."""

    def normalize(raw: object, _ctx: RecordCtx) -> str | None:
        value = clean_text(raw, max_chars)
        if value is not None and value.lower().startswith(_TEL_PREFIX):
            value = value[len(_TEL_PREFIX) :].strip() or None
        return value

    return normalize


def cid_digits(raw: object, _ctx: RecordCtx) -> str | None:
    """A decimal CID given as ``int`` or digit string."""
    if type(raw) is int:
        return str(raw) if raw > 0 else None
    if isinstance(raw, str) and raw.strip().isdecimal() and raw.strip().isascii():
        return raw.strip()
    return None


def as_float(raw: object) -> float | None:
    """A finite ``int`` or ``float`` (never a ``bool``) as float, else ``None``."""
    if is_number(raw) and isinstance(raw, int | float):
        return float(raw)
    return None


def rating_number(raw: object, _ctx: RecordCtx) -> float | None:
    """A number as float, rounded to one decimal."""
    value = as_float(raw)
    return None if value is None else round(value, _RATING_DECIMALS)


def integer(raw: object, _ctx: RecordCtx) -> int | None:
    """An ``int`` (never a ``bool``)."""
    return raw if type(raw) is int else None


def count_from_text(raw: object, _ctx: RecordCtx) -> int | None:
    """Display text such as ``"1,234 reviews"``: every non-digit is dropped."""
    if not isinstance(raw, str) or len(raw) > _COUNT_TEXT_MAX_CHARS:
        return None
    digits = "".join(ch for ch in raw if ch.isascii() and ch.isdigit())
    return int(digits) if digits else None


def categories(max_chars: int, max_items: int) -> Norm[tuple[str, ...]]:
    """A list of category names, de-duplicated in order and capped."""

    def normalize(raw: object, _ctx: RecordCtx) -> tuple[str, ...] | None:
        if not isinstance(raw, list):
            return None
        seen: dict[str, None] = {}
        for item in raw:
            value = clean_text(item, max_chars)
            if value is None:
                return None
            seen.setdefault(value, None)
            if len(seen) == max_items:
                break
        return tuple(seen) or None

    return normalize


def geo_pair(lat_path: tuple[int, ...], lng_path: tuple[int, ...]) -> Norm[GeoPoint]:
    """A coordinate pair read from one node; both parts must be finite numbers in range."""

    def normalize(raw: object, _ctx: RecordCtx) -> GeoPoint | None:
        lat, lng = as_float(dig(raw, lat_path)), as_float(dig(raw, lng_path))
        if lat is None or lng is None or abs(lat) > MAX_LAT or abs(lng) > MAX_LNG:
            return None
        return GeoPoint(lat=lat, lng=lng)

    return normalize


def unwrap_url(raw: object, *, allow_bare: bool) -> str | None:
    """Return a direct public http(s) URL, unwrapping Google ``/url?q=`` redirects (02 §2.6)."""
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or len(value) > MAX_URL_CHARS:
        return None
    target = _follow_redirect(value)
    if target is None:
        return None
    if "://" not in target and allow_bare and _BARE_HOST.match(target):
        target = "http://" + target + ("" if "/" in target else "/")
    parts = split_http_url(target)
    if parts is None or parts.hostname is None:
        return None
    if is_google_or_ad_host(parts.hostname) or parts.path.startswith("/aclk"):
        return None
    netloc = parts.hostname if parts.port is None else f"{parts.hostname}:{parts.port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path, parts.query, parts.fragment))


def _follow_redirect(value: str) -> str | None:
    is_redirect = value.startswith("/url?")
    if not is_redirect:
        parts = split_http_url(value)
        is_redirect = (
            parts is not None
            and parts.hostname is not None
            and is_google_or_ad_host(parts.hostname)
            and parts.path == "/url"
        )
    if not is_redirect:
        return value
    query = parse_qs(urlsplit(value).query)
    for key in _REDIRECT_KEYS:
        targets = query.get(key)
        if targets:
            return next(iter(targets)).strip() or None
    return None


def url(*, allow_bare: bool) -> Norm[str]:
    """Normalizer around ``unwrap_url``; ``allow_bare`` turns ``host.tld`` into a URL."""

    def normalize(raw: object, _ctx: RecordCtx) -> str | None:
        return unwrap_url(raw, allow_bare=allow_bare)

    return normalize


def trimmed_url(raw: object, _ctx: RecordCtx) -> str | None:
    """A URL string, trimmed; validation happens in the validator."""
    if not isinstance(raw, str) or len(raw) > MAX_URL_CHARS:
        return None
    return raw.strip() or None


def review_count(raw: object, ctx: RecordCtx) -> int | None:
    """An ``int`` count, or display text such as ``"1,234 reviews"``."""
    if isinstance(raw, str):
        return count_from_text(raw, ctx)
    return integer(raw, ctx)


def cid_from_data_id(resolved: dict[str, object]) -> str | None:
    """The decimal CID: the second hex half of the data id (spike S1, 02 §1.4)."""
    data_id = resolved.get("ids.data_id")
    if not isinstance(data_id, str):
        return None
    _, separator, tail = data_id.partition(":")
    if not separator or not tail.startswith("0x"):
        return None
    try:
        value = int(tail, 16)
    except ValueError:
        return None
    return str(value) if value > 0 else None


MAPS_PLACE_URL = "https://www.google.com/maps/place/?q=place_id:{place_id}"
MAPS_CID_URL = "https://www.google.com/maps?cid={cid}"


def maps_url_from_ids(resolved: dict[str, object]) -> str | None:
    """A listing link synthesized from the place id, else the CID (02 §1.4)."""
    place_id = resolved.get("ids.place_id")
    if isinstance(place_id, str):
        return MAPS_PLACE_URL.format(place_id=place_id)
    cid = resolved.get("ids.cid")
    if isinstance(cid, str):
        return MAPS_CID_URL.format(cid=cid)
    return None
