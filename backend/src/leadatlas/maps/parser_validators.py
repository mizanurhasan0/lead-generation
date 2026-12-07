"""Canary validators: pure plausibility predicates for parsed values (02-maps.md section 1.3).

``bool`` is never accepted as a number. Every regex is anchored and runs only after a
length check, so oversized remote text never reaches a pattern.
"""

import math
import re
from collections.abc import Mapping
from urllib.parse import SplitResult, urlsplit

from leadatlas.domain import GeoPoint, Weekday
from leadatlas.maps.parser_hosts import host_ok, is_google_or_ad_host

MAX_RATING = 5.0
MAX_REVIEW_COUNT = 50_000_000
MAX_URL_CHARS = 2_048
MAX_ATTRIBUTE_GROUPS = 40
MAX_HOURS_DAYS = 7
MAX_SLOT_CHARS = 40
CID_LIMIT = 2**64
MAX_LAT = 90.0
MAX_LNG = 180.0

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_CID = re.compile(r"^[1-9][0-9]{0,19}$")
_DATA_ID = re.compile(r"^0x[0-9a-f]{1,16}:0x[0-9a-f]{1,16}$")
_PLACE_ID = re.compile(r"^ChIJ[A-Za-z0-9_-]{10,250}$")
_POSTAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 -]*[A-Za-z0-9]$")
_PLUS_ALPHABET = "[23456789CFGHJMPQRVWX]"
_PLUS_CODE = re.compile(rf"^{_PLUS_ALPHABET}{{4,8}}\+{_PLUS_ALPHABET}{{2,3}}( .{{1,60}})?$")
_TZ = re.compile(r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2}$")
_LETTER = re.compile(r"[^\W\d_]")

_COUNTRY_CHARS = 2
_CID_MAX_DIGITS = 20
_DATA_ID_MAX_CHARS = 40
_PLACE_ID_MAX_CHARS = 254
_POSTAL_MIN, _POSTAL_MAX = 2, 12
_PHONE_MAX_CHARS = 40
_PHONE_MIN_DIGITS, _PHONE_MAX_DIGITS = 5, 20
_PHONE_MAX_LETTERS = 4
_PLUS_CODE_MAX_CHARS = 80
_TZ_MAX_CHARS = 64
_HOURS_WORDS = frozenset({"closed", "open 24 hours"})
MAX_EXACT_INT = 2**53
"""Larger ints are not plausible numbers here and would overflow ``float()``."""


def is_number(value: object) -> bool:
    """True for a finite ``float`` or an ``int`` within ±2**53; never a ``bool``.

    Huge JSON integers are rejected here because ``float()`` or ``math.isfinite`` would
    raise ``OverflowError`` on them, and normalizers must never raise.
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return abs(value) <= MAX_EXACT_INT
    return isinstance(value, float) and math.isfinite(value)


def rating_ok(value: float) -> bool:
    """A rating is a number in 0..5."""
    return is_number(value) and 0 <= value <= MAX_RATING


def review_count_ok(value: int) -> bool:
    """A review count is an ``int`` in 0..50,000,000."""
    return type(value) is int and 0 <= value <= MAX_REVIEW_COUNT


def location_ok(value: GeoPoint) -> bool:
    """A coordinate pair is in range and is not the null island ``(0, 0)``."""
    in_range = -MAX_LAT <= value.lat <= MAX_LAT and -MAX_LNG <= value.lng <= MAX_LNG
    return in_range and (value.lat, value.lng) != (0.0, 0.0)


def country_ok(value: str) -> bool:
    """ISO 3166-1 alpha-2, upper case."""
    return len(value) == _COUNTRY_CHARS and _COUNTRY.match(value) is not None


def cid_ok(value: str) -> bool:
    """A decimal CID: up to 20 digits without a leading zero and below 2**64."""
    if len(value) > _CID_MAX_DIGITS or _CID.match(value) is None:
        return False
    return int(value) < CID_LIMIT


def data_id_ok(value: str) -> bool:
    """The ``0x<hex>:0x<hex>`` feature id (lower-cased before matching)."""
    return len(value) <= _DATA_ID_MAX_CHARS and _DATA_ID.match(value.lower()) is not None


def place_id_ok(value: str) -> bool:
    """A ``ChIJ...`` place id."""
    return len(value) <= _PLACE_ID_MAX_CHARS and _PLACE_ID.match(value) is not None


def postal_ok(value: str) -> bool:
    """A postal code of 2..12 letters, digits, spaces and dashes."""
    return _POSTAL_MIN <= len(value) <= _POSTAL_MAX and _POSTAL.match(value) is not None


def phone_like(value: str) -> bool:
    """At most 40 chars with 5..20 digits and at most 4 letters (allows "ext")."""
    if len(value) > _PHONE_MAX_CHARS:
        return False
    digits = sum(ch.isdigit() for ch in value)
    letters = sum(ch.isalpha() for ch in value)
    return _PHONE_MIN_DIGITS <= digits <= _PHONE_MAX_DIGITS and letters <= _PHONE_MAX_LETTERS


def plus_code_ok(value: str) -> bool:
    """An Open Location Code, optionally followed by a locality."""
    return len(value) <= _PLUS_CODE_MAX_CHARS and _PLUS_CODE.match(value) is not None


def tz_ok(value: str) -> bool:
    """``UTC`` or an IANA zone name such as ``America/Chicago``."""
    if value == "UTC":
        return True
    return len(value) <= _TZ_MAX_CHARS and _TZ.match(value) is not None


def text_ok(value: str, max_chars: int) -> bool:
    """Non-empty after trimming, at most ``max_chars`` and free of control characters."""
    if not value.strip() or len(value) > max_chars:
        return False
    return _CONTROL.search(value) is None


def has_letter(value: str) -> bool:
    """True when the text contains at least one letter."""
    return _LETTER.search(value) is not None


def hours_ok(value: Mapping[Weekday, tuple[str, ...]]) -> bool:
    """1..7 days; every slot is short and has a digit or reads "closed" / "open 24 hours"."""
    if not 1 <= len(value) <= MAX_HOURS_DAYS:
        return False
    for slots in value.values():
        for slot in slots:
            if len(slot) > MAX_SLOT_CHARS:
                return False
            if not any(ch.isdigit() for ch in slot) and slot.casefold() not in _HOURS_WORDS:
                return False
    return True


def split_http_url(value: str) -> SplitResult | None:
    """Split an absolute ``http``/``https`` URL with a valid dotted host and no userinfo."""
    if len(value) > MAX_URL_CHARS:
        return None
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises ValueError for a malformed port
    except ValueError:
        return None
    host = parts.hostname
    if parts.scheme.lower() not in {"http", "https"} or host is None or not host_ok(host):
        return None
    if "@" in parts.netloc:
        return None
    return parts


def public_http_url(value: str) -> bool:
    """An absolute http(s) URL that does not point at Google or an ad host."""
    parts = split_http_url(value)
    if parts is None or parts.hostname is None:
        return False
    return not is_google_or_ad_host(parts.hostname) and not parts.path.startswith("/aclk")


def https_url(value: str) -> bool:
    """An absolute https URL (Google hosts allowed), used for thumbnails."""
    parts = split_http_url(value)
    return parts is not None and parts.scheme.lower() == "https"


def attributes_ok(value: Mapping[str, tuple[str, ...]]) -> bool:
    """At most 40 attribute groups."""
    return len(value) <= MAX_ATTRIBUTE_GROUPS


def categories_ok(value: tuple[str, ...], max_chars: int) -> bool:
    """A non-empty list of plausible category names."""
    return len(value) > 0 and all(text_ok(v, max_chars) for v in value)
