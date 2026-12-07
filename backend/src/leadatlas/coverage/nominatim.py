"""Nominatim request building, response parsing and hit selection (03 A1.2 to A1.4).

Pure functions only; the HTTP round trip lives in ``geocoder.py``.
"""

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from leadatlas.coverage.geo import KM_PER_DEG_LAT, checked_bbox, lng_scale
from leadatlas.domain import GeoArea, GeocoderUnavailable, GeoPoint, InvalidInput, LocationNotFound

SEARCH_PATH = "/search"
RESULT_LIMIT = 10
MIN_QUERY_CHARS = 2
MAX_QUERY_CHARS = 120
MAX_NAME_CHARS = 200
CITY_MIN_SIDE_KM = 1.0
CACHE_KEY_PREFIX = "city|v1|"
"""Bump the version when the selection rules change, so old choices are not reused."""
BOX_FIELDS = 4

SETTLEMENT_TIER = 0
REGION_TIER = 1
COUNTRY_TIER = 2
TIERS: Mapping[str, int] = {
    **dict.fromkeys(
        (
            "city",
            "town",
            "village",
            "municipality",
            "borough",
            "suburb",
            "city_district",
            "district",
            "quarter",
            "neighbourhood",
            "hamlet",
        ),
        SETTLEMENT_TIER,
    ),
    **dict.fromkeys(
        (
            "county",
            "state_district",
            "state",
            "province",
            "region",
            "island",
            "archipelago",
            "postcode",
        ),
        REGION_TIER,
    ),
    "country": COUNTRY_TIER,
}
OUTLINE_OSM_TYPES = frozenset({"relation", "way"})
POI_HINT = "matches are points of interest; use a radius search around the address instead"
_WHITESPACE = re.compile(r"\s+")
_SPACED_COMMA = re.compile(r"\s*,\s*")
_COUNTRY = re.compile(r"^[a-z]{2}$")


@dataclass(frozen=True, slots=True)
class NominatimHit:
    """The fields of one search hit we use. ``None`` marks a missing or unparseable value."""

    index: int
    lat: float | None
    lon: float | None
    box: tuple[float, float, float, float] | None
    """``(south, north, west, east)`` in degrees."""
    addresstype: str | None
    category: str | None
    type: str | None
    osm_type: str | None
    importance: float
    display_name: str | None
    country_code: str | None
    """Lower-case ISO alpha-2, as Nominatim reports it."""


def clean_query(name: str) -> str:
    """Return ``name`` trimmed with inner whitespace collapsed; ``InvalidInput`` unless 2..120
    characters remain."""
    query = _WHITESPACE.sub(" ", name).strip()
    if not MIN_QUERY_CHARS <= len(query) <= MAX_QUERY_CHARS:
        msg = f"City name must be {MIN_QUERY_CHARS} to {MAX_QUERY_CHARS} characters long"
        raise InvalidInput(msg)
    return query


def cache_key(name: str, country_code: str | None) -> str:
    """Return the geocode cache key, e.g. ``city|v1|dhaka|BD``.

    The name is NFKC-normalized, case-folded, whitespace-collapsed and stripped, with no spaces
    around commas.
    """
    norm = _WHITESPACE.sub(" ", unicodedata.normalize("NFKC", name).casefold()).strip()
    norm = _SPACED_COMMA.sub(",", norm)
    return f"{CACHE_KEY_PREFIX}{norm}|{country_code or ''}"


def search_params(query: str, country_code: str | None) -> dict[str, str]:
    """Return the exact query parameters of a city search."""
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": str(RESULT_LIMIT),
        "addressdetails": "1",
        "layer": "address",
        "accept-language": "en",
    }
    if country_code is not None:
        params["countrycodes"] = country_code.lower()
    return params


def user_agent(base: str, contact: str | None) -> str:
    """Return the identifying User-Agent; the contact is appended only when configured."""
    return base if contact is None else f"{base} ({contact})"


def parse_hits(payload: object) -> tuple[NominatimHit, ...]:
    """Parse a decoded JSON response. A body that is not a list raises ``GeocoderUnavailable``;
    items that are not objects are skipped."""
    if not isinstance(payload, list):
        msg = "Geocoder answered with an unexpected response format"
        raise GeocoderUnavailable(msg)
    return tuple(_hit(i, item) for i, item in enumerate(payload) if isinstance(item, dict))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _box(value: object) -> tuple[float, float, float, float] | None:
    if not isinstance(value, list) or len(value) != BOX_FIELDS:
        return None
    south, north, west, east = (_number(v) for v in value)
    if south is None or north is None or west is None or east is None:
        return None
    return (south, north, west, east)


def _hit(index: int, raw: Mapping[str, object]) -> NominatimHit:
    address = raw.get("address")
    country = address.get("country_code") if isinstance(address, dict) else None
    return NominatimHit(
        index=index,
        lat=_number(raw.get("lat")),
        lon=_number(raw.get("lon")),
        box=_box(raw.get("boundingbox")),
        addresstype=_text(raw.get("addresstype")),
        category=_text(raw.get("category")),
        type=_text(raw.get("type")),
        osm_type=_text(raw.get("osm_type")),
        importance=_number(raw.get("importance")) or 0.0,
        display_name=_text(raw.get("display_name")),
        country_code=_text(country),
    )


def tier_of(hit: NominatimHit) -> int | None:
    """Return the hit's tier (0 settlement, 1 region, 2 country) or ``None`` when rejected."""
    if hit.addresstype is not None:
        return TIERS.get(hit.addresstype)
    if hit.category == "boundary" and hit.type == "administrative":
        return REGION_TIER
    return None if hit.type is None else TIERS.get(hit.type)


def not_found_message(name: str, country_code: str | None) -> str:
    """Return the user-facing "not found" message."""
    where = f" in {country_code}" if country_code else ""
    return f"No place found for '{name}'{where}"


def choose_hit(
    hits: Sequence[NominatimHit], country_code: str | None, *, name: str = ""
) -> NominatimHit:
    """Pick the hit to use: lowest tier, then highest importance, real outlines before points,
    then response order. Raises ``LocationNotFound`` (``name`` goes into the message)."""
    valid = [
        h
        for h in hits
        if h.box is not None
        and h.lat is not None
        and h.lon is not None
        and h.box[0] < h.box[1]
        and h.box[2] < h.box[3]
    ]
    if country_code is not None:
        valid = [h for h in valid if (h.country_code or "").upper() == country_code.upper()]
    tiered = [(t, h) for h in valid if (t := tier_of(h)) is not None]
    if not tiered:
        msg = not_found_message(name, country_code)
        raise LocationNotFound(f"{msg}: {POI_HINT}" if valid else msg)
    best = min(t for t, _ in tiered)
    candidates = [h for t, h in tiered if t == best]
    candidates.sort(key=lambda h: (-h.importance, h.osm_type not in OUTLINE_OSM_TYPES, h.index))
    return candidates[0]


def area_from_hit(hit: NominatimHit, query: str, country_code: str | None) -> GeoArea:
    """Build the area of a chosen hit; boxes under 1 km per side grow to 1 km around their centre.

    Raises ``InvalidInput`` when the box reaches beyond the polar limit or the antimeridian.
    """
    if hit.box is None or hit.lat is None or hit.lon is None:
        msg = "hit without coordinates cannot become an area"
        raise ValueError(msg)
    south, north, west, east = hit.box
    mid_lat, mid_lng = (south + north) / 2, (west + east) / 2
    if (north - south) * KM_PER_DEG_LAT < CITY_MIN_SIDE_KM:
        half = CITY_MIN_SIDE_KM / KM_PER_DEG_LAT / 2
        south, north = mid_lat - half, mid_lat + half
    km_per_deg_lng = KM_PER_DEG_LAT * lng_scale(mid_lat)
    if (east - west) * km_per_deg_lng < CITY_MIN_SIDE_KM:
        half = CITY_MIN_SIDE_KM / km_per_deg_lng / 2
        west, east = mid_lng - half, mid_lng + half
    bbox = checked_bbox(south, west, north, east)
    inside = south <= hit.lat <= north and west <= hit.lon <= east
    center = GeoPoint(lat=hit.lat, lng=hit.lon) if inside else bbox.center()
    hit_cc = hit.country_code if hit.country_code and _COUNTRY.match(hit.country_code) else None
    return GeoArea(
        name=(hit.display_name or query)[:MAX_NAME_CHARS],
        center=center,
        bbox=bbox,
        country_code=hit_cc.upper() if hit_cc else country_code,
        source="nominatim",
    )
