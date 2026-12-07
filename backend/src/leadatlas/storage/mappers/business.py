"""Mapping between ``Place`` / ``PhoneNumber`` and ``business`` rows (05-storage.md 13)."""

import uuid
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from leadatlas.domain.enums import WebsiteKind
from leadatlas.domain.models import Address, GeoPoint, PhoneNumber, Place, PlaceIds
from leadatlas.storage.identity import record_fingerprint
from leadatlas.storage.mappers.text import (
    DESCRIPTION_MAX,
    NAME_MAX,
    TEXT_MAX,
    clip,
    opt_text,
    opt_url,
)
from leadatlas.storage.records import BUSINESS_COLUMNS, BusinessRecord, categories_lc

_JSON_GROUPS = ("hours", "attributes")
_ARRAY_COLUMNS = ("prior_ids", "categories")


def _options(groups: Mapping[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for group, options in groups.items():
        key = opt_text(group)
        if key is None:
            continue
        kept = tuple(o for opt in options if (o := opt_text(opt)) is not None)
        result[key] = tuple(dict.fromkeys((*result.get(key, ()), *kept)))
    return result


def place_to_record(
    place: Place,
    phone: PhoneNumber | None,
    website_kind: WebsiteKind,
    website_domain: str | None,
) -> BusinessRecord:
    """Return ``place`` as a fresh row: caps applied, blank text as ``None``, fingerprint set.

    ``updated_at`` is ``place.fetched_at``; the repository stamps the clock time on write.
    """
    addr = place.address
    hours = None
    if place.hours is not None:
        hours = {
            str(day): tuple(clip(s, TEXT_MAX) for s in slots) for day, slots in place.hours.items()
        }
    domain = website_domain.lower() if website_domain is not None else None
    rec = BusinessRecord(
        place_id=opt_text(place.ids.place_id),
        cid=opt_text(place.ids.cid),
        data_id=opt_text(place.ids.data_id),
        name=clip(place.name, NAME_MAX),
        primary_category=opt_text(place.primary_category),
        categories=tuple(dict.fromkeys(c for v in place.categories if (c := opt_text(v)))),
        address_full=opt_text(addr.full),
        street=opt_text(addr.street),
        city=opt_text(addr.city),
        postal_code=opt_text(addr.postal_code),
        region=opt_text(addr.region),
        country_code=addr.country_code,
        lat=None if place.location is None else place.location.lat,
        lng=None if place.location is None else place.location.lng,
        phone_raw=opt_text(place.phone_raw),
        phone_e164=None if phone is None else phone.e164,
        phone_national=None if phone is None else clip(phone.national, TEXT_MAX),
        phone_region=None if phone is None else phone.country_code,
        phone_line_type=None if phone is None else str(phone.line_type),
        phone_valid=None if phone is None else phone.is_valid,
        website_url=opt_url(place.website_url),
        website_kind=str(website_kind),
        website_domain=domain if website_kind is WebsiteKind.SITE else None,
        rating=place.rating,
        review_count=place.review_count,
        price_level=opt_text(place.price_level),
        status_text=opt_text(place.status_text),
        plus_code=opt_text(place.plus_code),
        timezone=opt_text(place.timezone),
        description=opt_text(place.description, DESCRIPTION_MAX),
        maps_url=opt_url(place.maps_url),
        reservation_url=opt_url(place.reservation_url),
        order_url=opt_url(place.order_url),
        menu_url=opt_url(place.menu_url),
        thumbnail_url=opt_url(place.thumbnail_url),
        hours=hours,
        attributes=_options(place.attributes),
        last_source=str(place.source),
        first_seen_at=place.fetched_at,
        last_seen_at=place.fetched_at,
        updated_at=place.fetched_at,
    )
    return replace(rec, fingerprint=record_fingerprint(rec))


def record_to_values(rec: BusinessRecord) -> dict[str, Any]:
    """Column values for an INSERT or UPDATE (``id`` only when known)."""
    values: dict[str, Any] = {}
    for name in BUSINESS_COLUMNS:
        value = getattr(rec, name)
        if name == "id" and value is None:
            continue
        if name in _ARRAY_COLUMNS:
            value = list(value)
        elif name in _JSON_GROUPS and value is not None:
            value = {k: list(v) for k, v in value.items()}
        values[name] = value
    values["categories_lc"] = list(categories_lc(rec))
    return values


def _tuple_map(raw: Mapping[Any, Any] | None) -> dict[str, tuple[str, ...]] | None:
    if raw is None:
        return None
    return {str(k): tuple(v) for k, v in raw.items()}


def row_to_record(row: Mapping[Any, Any]) -> BusinessRecord:
    """Return the stored row as a record; arrays become tuples, JSON groups tuple-valued."""
    values = {name: row[name] for name in BUSINESS_COLUMNS}
    values["prior_ids"] = tuple(values["prior_ids"])
    values["categories"] = tuple(values["categories"])
    values["hours"] = _tuple_map(values["hours"])
    values["attributes"] = _tuple_map(values["attributes"]) or {}
    return BusinessRecord(**values)


def record_to_place(rec: BusinessRecord) -> Place:
    """The merged values as a ``Place``; ``source`` and ``fetched_at`` are the latest sighting."""
    location = None if rec.lat is None or rec.lng is None else GeoPoint(lat=rec.lat, lng=rec.lng)
    return Place.model_validate(
        {
            "ids": PlaceIds(place_id=rec.place_id, cid=rec.cid, data_id=rec.data_id),
            "name": rec.name,
            "primary_category": rec.primary_category,
            "categories": rec.categories,
            "address": Address(
                full=rec.address_full,
                street=rec.street,
                city=rec.city,
                postal_code=rec.postal_code,
                region=rec.region,
                country_code=rec.country_code,
            ),
            "location": location,
            "phone_raw": rec.phone_raw,
            "website_url": rec.website_url,
            "rating": rec.rating,
            "review_count": rec.review_count,
            "price_level": rec.price_level,
            "hours": rec.hours,
            "status_text": rec.status_text,
            "plus_code": rec.plus_code,
            "timezone": rec.timezone,
            "description": rec.description,
            "maps_url": rec.maps_url,
            "reservation_url": rec.reservation_url,
            "order_url": rec.order_url,
            "menu_url": rec.menu_url,
            "thumbnail_url": rec.thumbnail_url,
            "attributes": rec.attributes,
            "source": rec.last_source,
            "fetched_at": rec.last_seen_at,
        }
    )


def record_to_phone(rec: BusinessRecord) -> PhoneNumber | None:
    """The normalised listing phone, or ``None`` when unknown."""
    if rec.phone_e164 is None:
        return None
    return PhoneNumber.model_validate(
        {
            "e164": rec.phone_e164,
            "national": rec.phone_national,
            "country_code": rec.phone_region,
            "line_type": rec.phone_line_type,
            "is_valid": rec.phone_valid,
        }
    )


def business_id_of(rec: BusinessRecord) -> uuid.UUID:
    """The id of a stored record (a programmer error when it was never inserted)."""
    if rec.id is None:
        msg = "business record has no id yet"
        raise ValueError(msg)
    return rec.id
