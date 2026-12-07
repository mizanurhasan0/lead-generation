"""The declarative path table: every index position the parser knows (02-maps.md section 1).

This file is data only. No other module of the parser contains a positional index, so
following a Google layout change is a one-line edit here. Primary paths are the ones
spike S1 verified (``spikes/findings.md``, field table); fallbacks follow in order.
Provenance notes: G / H = research notes 01 / 03, S1 = verified by the spike.

Slots ``57`` and ``157`` (owner), ``142`` and ``175`` (review snippet and reviews) are
never read (02 §1.5).
"""

from collections.abc import Callable
from typing import Any

from leadatlas.maps.parser_normalize import (
    address_text,
    categories,
    cid_digits,
    cid_from_data_id,
    geo_pair,
    lower_text,
    maps_url_from_ids,
    phone_text,
    rating_number,
    review_count,
    text,
    trimmed_url,
    upper_text,
    url,
)
from leadatlas.maps.parser_shapes import attributes, entries_with_code, hours
from leadatlas.maps.parser_types import Anchor, Candidate, FieldRule, PayloadKind
from leadatlas.maps.parser_validators import (
    attributes_ok,
    categories_ok,
    cid_ok,
    country_ok,
    data_id_ok,
    has_letter,
    hours_ok,
    https_url,
    location_ok,
    phone_like,
    place_id_ok,
    plus_code_ok,
    postal_ok,
    public_http_url,
    rating_ok,
    review_count_ok,
    text_ok,
    tz_ok,
)

# ---------------------------------------------------------------- record locators (02 §2.3)

SEARCH_RECORDS = (64,)
"""``root[64]``: list of result entries (S1/S2: embedded state, preload and scroll XHR)."""
ENTRY_BUSINESS = (1,)
"""Inside a ``root[64]`` entry, the business array."""
LEGACY_CONTAINER = (0, 1)
"""``root[0][1]``: legacy container used when pb block 34 is absent (S1)."""
LEGACY_HEADER_ITEMS = 1
"""The first legacy item is a header, not a result."""
LEGACY_BUSINESS = (14,)
"""Inside a legacy item, the business array."""
PLACE_BUSINESS = (6,)
"""Place-page state: ``root[6]`` is the business array (G; no fixture yet)."""
PLACE_EMBEDDED = ((3, 6), (3, 5))
"""Place-page whole state: where the prefixed payload string sits (G)."""

# ---------------------------------------------------------------- record detection (02 §2.4)

DATA_ID_SLOT = (10,)
PLACE_ID_SLOT = (78,)
NAME_SLOT = (11,)

ORDER_ENTRY_CODE = 4
"""Type code of an "order online" entry in ``75.0`` (S1 fixtures: toasttab, foodpanda, doordash).
Other codes seen: 3 (venue booking, e.g. Peerspace) and 1 (a page link, e.g. Facebook)."""

NEVER_READ_SLOTS = frozenset({57, 157, 142, 175})
"""Owner and review slots; a test asserts that no candidate starts with one of them."""

# ---------------------------------------------------------------- caps (02 §1.4, §2.9)

NAME_CHARS = 300
ADDRESS_CHARS = 500
ADDRESS_LINES = 2
STREET_CHARS = 200
CITY_CHARS = 120
POSTAL_CHARS = 16
COUNTRY_CHARS = 8
PHONE_CHARS = 40
CATEGORY_CHARS = 100
MAX_CATEGORIES = 20
PRICE_CHARS = 32
STATUS_CHARS = 160
PLUS_CODE_CHARS = 80
TZ_CHARS = 64
DESCRIPTION_CHARS = 2_000
ID_CHARS = 254


def _text_ok(max_chars: int) -> Callable[[str], bool]:
    return lambda value: text_ok(value, max_chars)


def _status_ok(value: str) -> bool:
    return text_ok(value, STATUS_CHARS) and has_letter(value)


def _categories_ok(value: tuple[str, ...]) -> bool:
    return categories_ok(value, CATEGORY_CHARS)


def _c(*path: int, note: str = "", scan: bool = False) -> Candidate:
    return Candidate(path=path, scan=scan, note=note)


_LINK = url(allow_bare=False)

PATH_TABLE: tuple[FieldRule[Any], ...] = (
    # name and ids first: later rules read them (02 §2.5)
    FieldRule("name", (_c(11, note="G H S1"),), text(NAME_CHARS), _text_ok(NAME_CHARS), dense=True),
    FieldRule(
        "ids.data_id",
        (_c(10, note="G H S1"), _c(227, 0, 0, note="S1")),
        lower_text(ID_CHARS),
        data_id_ok,
        dense=True,
    ),
    FieldRule(
        "ids.place_id",
        (_c(78, note="G H S1"), _c(227, 0, 4, note="S1")),
        text(ID_CHARS),
        place_id_ok,
        dense=True,
    ),
    FieldRule(
        "ids.cid",
        # S1: search records carry no decimal CID; the place-page path is an untested cross-check
        (
            Candidate(
                (25, 3, 0, 13, 0, 0, 1),
                Anchor.ROOT,
                kinds=frozenset({PayloadKind.PLACE}),
                note="G, place page, untested",
            ),
        ),
        cid_digits,
        cid_ok,
        derive=cid_from_data_id,
    ),
    FieldRule(
        "location",
        (_c(9, note="G H S1: lat 9.2, lng 9.3"),),
        geo_pair((2,), (3,)),
        location_ok,
        dense=True,
    ),
    FieldRule(
        "address.full",
        # S1: 39 is the address without the name; 18 is "<name>, <address>"; 2 = address lines
        (_c(39, note="H S1"), _c(18, note="G H S1, name-prefixed"), _c(2, note="H lines")),
        address_text(ADDRESS_CHARS, max_lines=ADDRESS_LINES),
        _text_ok(ADDRESS_CHARS),
    ),
    FieldRule(
        "address.street",
        (_c(183, 1, 1, note="G S1"), _c(82, 1, note="H S1")),
        text(STREET_CHARS),
        _text_ok(STREET_CHARS),
    ),
    FieldRule(
        "address.city",
        (_c(183, 1, 3, note="G S1"), _c(82, 3, note="S1")),
        text(CITY_CHARS),
        _text_ok(CITY_CHARS),
    ),
    FieldRule(
        "address.postal_code", (_c(183, 1, 4, note="G H S1"),), text(POSTAL_CHARS), postal_ok
    ),
    FieldRule(
        "address.region",
        (_c(183, 1, 5, note="G H S1, absent in BD"),),
        text(CITY_CHARS),
        _text_ok(CITY_CHARS),
    ),
    FieldRule(
        "address.country_code",
        (_c(183, 1, 6, note="G S1"), _c(243, note="H S1")),
        upper_text(COUNTRY_CHARS),
        country_ok,
    ),
    FieldRule(
        "phone_raw",
        (
            _c(178, 0, 0, note="G H S1"),
            _c(178, 0, 5, 0, note="H S1, tel URI"),
            _c(178, 0, 3, note="H S1, digits"),
        ),
        phone_text(PHONE_CHARS),
        phone_like,
    ),
    FieldRule(
        "website_url",
        (_c(7, 0, note="G H S1"), _c(7, 1, note="H S1, bare domain")),
        url(allow_bare=True),
        public_http_url,
    ),
    FieldRule(
        "primary_category",
        (_c(13, 0, note="G H S1"),),
        text(CATEGORY_CHARS),
        _text_ok(CATEGORY_CHARS),
        dense=True,
    ),
    FieldRule(
        "categories",
        (_c(13, note="G H S1"),),
        categories(CATEGORY_CHARS, MAX_CATEGORIES),
        _categories_ok,
        dense=True,
    ),
    FieldRule("rating", (_c(4, 7, note="G H S1"),), rating_number, rating_ok),
    FieldRule(
        "review_count",
        (_c(4, 8, note="G H S1"), _c(4, 3, 1, note="H S1, text")),
        review_count,
        review_count_ok,
    ),
    FieldRule(
        "price_level",
        (_c(4, 2, note="G H, no data in S1"),),
        text(PRICE_CHARS),
        _text_ok(PRICE_CHARS),
    ),
    FieldRule("hours", (_c(203, 0, note="G H S1"),), hours, hours_ok),
    FieldRule(
        "status_text",
        (_c(203, 1, 4, 0, note="H S1, full"), _c(203, 1, 8, 0, note="H S1, short")),
        text(STATUS_CHARS),
        _status_ok,
    ),
    FieldRule(
        "plus_code",
        (_c(183, 1, 1, scan=True, note="S1: stands in for a street"),),
        text(PLUS_CODE_CHARS),
        plus_code_ok,
    ),
    FieldRule("timezone", (_c(30, note="G H S1"),), text(TZ_CHARS), tz_ok),
    FieldRule(
        "description",
        (_c(32, 1, 1, note="G S1, partly"),),
        text(DESCRIPTION_CHARS, truncate=True),
        _text_ok(DESCRIPTION_CHARS),
    ),
    FieldRule(
        "reservation_url",
        (_c(46, 0, 0, note="H S1, rare"), _c(46, scan=True, note="G")),
        _LINK,
        public_http_url,
    ),
    FieldRule(
        "order_url",
        (
            Candidate(
                (75, 0),
                scan=True,
                select=entries_with_code(code=(0,), value=ORDER_ENTRY_CODE),
                note="G H; only order entries (S1: code 4), leaf varies",
            ),
        ),
        _LINK,
        public_http_url,
    ),
    FieldRule(
        "menu_url", (_c(38, scan=True, note="G, always null in S1"),), _LINK, public_http_url
    ),
    FieldRule("thumbnail_url", (_c(37, 0, 0, 6, 0, note="H S1"),), trimmed_url, https_url),
    FieldRule(
        "attributes",
        (_c(100, 1, note="G H S1"),),
        attributes(group_name=(1,), group_options=(2,), option_name=(1,), option_flag=(2, 0)),
        attributes_ok,
    ),
    FieldRule("maps_url", (), trimmed_url, derive=maps_url_from_ids),
)
"""Every parsed ``Place`` field, resolved in this order; candidate 0 is primary."""
