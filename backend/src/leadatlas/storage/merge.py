"""Merge policy for ``business`` rows (05-storage.md section 4) and row folding (3.4). Pure.

Rules: LATEST (latest non-null wins), LATEST-EQ (replace only with a non-equivalent non-null),
FILL (only a null is filled), UNION (nothing is removed). A stale observation
(``fetched_at < last_seen_at``) turns LATEST and LATEST-EQ into FILL.
"""

from dataclasses import replace
from datetime import datetime
from typing import Any

from leadatlas.storage.identity import ID_KINDS, id_key, record_fingerprint
from leadatlas.storage.records import Attributes, BusinessRecord

MAX_PRIOR_IDS = 20
LOCATION_EPSILON = 1e-6
WEBSITE_SITE = "site"
WEBSITE_INVALID = "invalid"

LATEST_FIELDS = (
    "name",
    "primary_category",
    "rating",
    "review_count",
    "price_level",
    "status_text",
    "description",
    "reservation_url",
    "order_url",
    "menu_url",
    "hours",
)
ADDRESS_FIELDS = ("address_full", "street", "city", "postal_code", "region", "country_code")
FILL_FIELDS = ("plus_code", "timezone", "maps_url", "thumbnail_url")
PHONE_GROUP = ("phone_e164", "phone_national", "phone_region", "phone_line_type", "phone_valid")
WEBSITE_GROUP = ("website_url", "website_kind", "website_domain")

# changed_fields name -> columns compared (05 section 4, last column of the table).
CHANGE_GROUPS: dict[str, tuple[str, ...]] = {
    "ids": (*ID_KINDS, "prior_ids"),
    "name": ("name",),
    "primary_category": ("primary_category",),
    "categories": ("categories",),
    "address": ADDRESS_FIELDS,
    "location": ("lat", "lng"),
    "phone_raw": ("phone_raw",),
    "phone": PHONE_GROUP,
    "website_url": ("website_url", "website_domain"),
    "website_kind": ("website_kind",),
    "attributes": ("attributes",),
    **{name: (name,) for name in LATEST_FIELDS if name not in {"name", "primary_category"}},
    **{name: (name,) for name in FILL_FIELDS},
}


def _union(old: tuple[str, ...], new: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*old, *new)))


def _union_attributes(old: Attributes, new: Attributes) -> Attributes:
    merged = {group: tuple(options) for group, options in old.items()}
    for group, options in new.items():
        merged[group] = _union(merged.get(group, ()), tuple(options))
    return merged


def _merge_ids(existing: BusinessRecord, incoming: BusinessRecord) -> dict[str, Any]:
    """Id columns (05 3.3): a new differing id replaces the old one, which goes to prior_ids."""
    updates: dict[str, Any] = {}
    prior = list(existing.prior_ids)
    for kind in ID_KINDS:
        new = getattr(incoming, kind)
        old = getattr(existing, kind)
        if new is None or new == old or id_key(kind, new) in existing.prior_ids:
            continue
        if old is not None:
            prior.append(id_key(kind, old))
        updates[kind] = new
    prior_ids = tuple(dict.fromkeys(prior))[-MAX_PRIOR_IDS:]
    if prior_ids != existing.prior_ids:
        updates["prior_ids"] = prior_ids
    return updates


def _location_differs(existing: BusinessRecord, incoming: BusinessRecord) -> bool:
    assert incoming.lat is not None  # noqa: S101 - caller checked; narrows the type
    assert incoming.lng is not None  # noqa: S101
    if existing.lat is None or existing.lng is None:
        return True
    return (
        abs(existing.lat - incoming.lat) >= LOCATION_EPSILON
        or abs(existing.lng - incoming.lng) >= LOCATION_EPSILON
    )


def _merge_phone(e: BusinessRecord, i: BusinessRecord, *, stale: bool) -> dict[str, Any]:
    if i.phone_e164 is not None:
        if e.phone_e164 == i.phone_e164 or (stale and e.phone_e164 is not None):
            return {}
        group = {name: getattr(i, name) for name in PHONE_GROUP}
        if i.phone_raw is not None and not (stale and e.phone_raw is not None):
            group["phone_raw"] = i.phone_raw
        return group
    if i.phone_raw is not None and e.phone_e164 is None:
        if stale and e.phone_raw is not None:
            return {}
        return {"phone_raw": i.phone_raw}
    return {}


def _merge_website(e: BusinessRecord, i: BusinessRecord, *, stale: bool) -> dict[str, Any]:
    if i.website_url is None:
        return {}
    if e.website_url is not None:
        if stale:
            return {}
        if i.website_kind == WEBSITE_INVALID and e.website_kind != WEBSITE_INVALID:
            return {}
        if (
            i.website_kind == e.website_kind
            and e.website_domain is not None
            and i.website_domain == e.website_domain
        ):
            return {}
    return {name: getattr(i, name) for name in WEBSITE_GROUP}


def _merge_content(e: BusinessRecord, i: BusinessRecord, *, stale: bool) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for name in (*LATEST_FIELDS, *ADDRESS_FIELDS):
        new = getattr(i, name)
        if new is not None and (not stale or getattr(e, name) is None):
            updates[name] = new
    for name in FILL_FIELDS:
        if getattr(e, name) is None and getattr(i, name) is not None:
            updates[name] = getattr(i, name)
    if i.lat is not None and ((e.lat is None) if stale else _location_differs(e, i)):
        updates["lat"], updates["lng"] = i.lat, i.lng
    updates.update(_merge_phone(e, i, stale=stale))
    updates.update(_merge_website(e, i, stale=stale))
    updates["categories"] = _union(e.categories, i.categories)
    updates["attributes"] = _union_attributes(e.attributes, i.attributes)
    return updates


def changed_fields(before: BusinessRecord, after: BusinessRecord) -> frozenset[str]:
    """Names of the section 4 field groups whose stored values differ."""
    return frozenset(
        name
        for name, columns in CHANGE_GROUPS.items()
        if any(getattr(before, c) != getattr(after, c) for c in columns)
    )


def created_fields(rec: BusinessRecord) -> frozenset[str]:
    """Names of every field group stored non-null and non-empty in a new row.

    ``website_kind`` counts as set when it is not ``none``.
    """
    names = set()
    for name, columns in CHANGE_GROUPS.items():
        values = [getattr(rec, c) for c in columns]
        if name == "website_kind":
            if rec.website_kind != "none":
                names.add(name)
        elif any(v is not None and v not in ((), {}) for v in values):
            names.add(name)
    return frozenset(names)


def _with_fingerprint(rec: BusinessRecord) -> BusinessRecord:
    # 05 3.2: recomputed while the row has a Google id; for an id-less row it is the identity.
    if not rec.has_google_id():
        return rec
    return replace(rec, fingerprint=record_fingerprint(rec))


def merge_business(
    existing: BusinessRecord, incoming: BusinessRecord, now: datetime
) -> tuple[BusinessRecord, frozenset[str]]:
    """Apply one observation to a stored row; return the new row and ``changed_fields``.

    ``incoming`` is the place as a fresh record (``last_seen_at`` = ``place.fetched_at``).
    """
    stale = incoming.last_seen_at < existing.last_seen_at
    updates = _merge_ids(existing, incoming)
    updates.update(_merge_content(existing, incoming, stale=stale))
    if not stale:
        updates["last_source"] = incoming.last_source
    updates["first_seen_at"] = min(existing.first_seen_at, incoming.first_seen_at)
    updates["last_seen_at"] = max(existing.last_seen_at, incoming.last_seen_at)
    updates["seen_count"] = existing.seen_count + 1
    merged = _with_fingerprint(replace(existing, **updates))
    changed = changed_fields(existing, merged)
    if changed:
        merged = replace(merged, updated_at=now)
    return merged, changed


def _fold_ids(rec: BusinessRecord, other: BusinessRecord) -> dict[str, Any]:
    """Fill null ids from ``other``; its conflicting ids and ``prior_ids`` become prior ids."""
    updates: dict[str, Any] = {}
    prior = [*rec.prior_ids]
    for kind in ID_KINDS:
        theirs, ours = getattr(other, kind), getattr(rec, kind)
        if theirs is None or theirs == ours:
            continue
        if ours is None:
            updates[kind] = theirs
        else:
            prior.append(id_key(kind, theirs))
    current = {
        id_key(kind, value)
        for kind in ID_KINDS
        if (value := updates.get(kind, getattr(rec, kind))) is not None
    }
    united = _union(tuple(prior), other.prior_ids)
    updates["prior_ids"] = tuple(k for k in united if k not in current)[-MAX_PRIOR_IDS:]
    return updates


def fold_rows(survivor: BusinessRecord, others: tuple[BusinessRecord, ...]) -> BusinessRecord:
    """Fold merged-away rows into the survivor (05 3.4 steps 1 and 2).

    Content fields fill nulls only, union fields are united, null ids are filled, conflicting
    ids go to ``prior_ids``; ``first_seen_at`` is the minimum and ``seen_count`` the sum.
    """
    rec = survivor
    for other in others:
        updates = _fold_ids(rec, other)
        updates.update(_merge_content(rec, other, stale=True))
        updates["first_seen_at"] = min(rec.first_seen_at, other.first_seen_at)
        updates["last_seen_at"] = max(rec.last_seen_at, other.last_seen_at)
        updates["seen_count"] = rec.seen_count + other.seen_count
        rec = replace(rec, **updates)
    return rec
