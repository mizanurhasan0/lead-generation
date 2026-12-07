"""Pure rules of the detail enricher: which fields, identity check, merge (02-maps.md §6.2-6.3)."""

import math
import unicodedata
from collections.abc import Sequence

from leadatlas.domain import GeoPoint, Place, PlaceIds
from leadatlas.maps.tuning import DETAIL_MATCH_MAX_M

DETAIL_FIELDS = frozenset({"phone_raw", "website_url", "hours"})
"""The only fields a detail lookup may fill (02 §6)."""
EARTH_RADIUS_M = 6_371_008.8
"""Mean Earth radius (IUGG), for the 150 m corroboration distance."""


def wanted_fields(place: Place, needed: frozenset[str]) -> frozenset[str]:
    """Fields that are needed, fillable here, and still unknown on ``place``."""
    return frozenset(f for f in needed & DETAIL_FIELDS if getattr(place, f) is None)


def _id_pairs(a: PlaceIds, b: PlaceIds) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    if a.data_id is not None and b.data_id is not None:
        pairs.append((a.data_id.lower(), b.data_id.lower()))
    if a.place_id is not None and b.place_id is not None:
        pairs.append((a.place_id, b.place_id))
    if a.cid is not None and b.cid is not None:
        pairs.append((a.cid, b.cid))
    return pairs


def _name_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def distance_m(a: GeoPoint, b: GeoPoint) -> float:
    """Great-circle distance in metres (haversine)."""
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    d_lat = lat2 - lat1
    d_lng = math.radians(b.lng - a.lng)
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lng / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def shares_id(place: Place, candidate: Place) -> bool:
    """Whether both records carry the same ``data_id``, ``place_id`` or ``cid``."""
    return any(left == right for left, right in _id_pairs(place.ids, candidate.ids))


def name_only_alike(place: Place, candidate: Place) -> bool:
    """No id type in common, and equal names within 150 m (distance skipped if either is unlocated).

    This is corroboration, not identity: two different businesses can pass it.
    """
    if _id_pairs(place.ids, candidate.ids):
        return False  # id types in common but none equal: another business, whatever the name
    if _name_key(place.name) != _name_key(candidate.name):
        return False
    if place.location is None or candidate.location is None:
        return True
    return distance_m(place.location, candidate.location) <= DETAIL_MATCH_MAX_M


def same_place(place: Place, candidate: Place) -> bool:
    """02 §6.3: one shared id; with no id type in common, equal names within 150 m."""
    return shares_id(place, candidate) or name_only_alike(place, candidate)


def choose_candidate(place: Place, candidates: Sequence[Place]) -> Place | None:
    """02 §6.3: the one record of a detail answer that is ``place``, or ``None``.

    A record sharing an id with ``place`` is it, whatever else the answer holds. Without a
    shared id a record must be the only same-named one within 150 m: several of them are
    ambiguous and none is used ("never take the first record on faith").
    """
    for candidate in candidates:
        if shares_id(place, candidate):
            return candidate
    alike = [c for c in candidates if name_only_alike(place, c)]
    return alike[0] if len(alike) == 1 else None


def merge_fields(place: Place, candidate: Place, wanted: frozenset[str]) -> dict[str, object]:
    """Values of ``candidate`` for the wanted fields that it has; nothing else is copied."""
    fills: dict[str, object] = {}
    for name in sorted(wanted):
        value = getattr(candidate, name)
        if value is not None and getattr(place, name) is None:
            fills[name] = value
    return fills
