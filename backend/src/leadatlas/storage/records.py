"""Storage-internal value records shared by the SQL repositories and the in-memory fakes.

A ``BusinessRecord`` holds exactly the stored columns of one ``business`` row (enum values as
their text). It never leaves the storage layer: mappers turn it into domain models.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime

type Hours = Mapping[str, tuple[str, ...]]
type Attributes = Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True, kw_only=True)
class BusinessRecord:
    """Column values of one ``business`` row; ``id`` is ``None`` before the first insert."""

    id: uuid.UUID | None = None
    place_id: str | None = None
    cid: str | None = None
    data_id: str | None = None
    prior_ids: tuple[str, ...] = ()
    fingerprint: str | None = None
    name: str
    primary_category: str | None = None
    categories: tuple[str, ...] = ()
    address_full: str | None = None
    street: str | None = None
    city: str | None = None
    postal_code: str | None = None
    region: str | None = None
    country_code: str | None = None
    lat: float | None = None
    lng: float | None = None
    phone_raw: str | None = None
    phone_e164: str | None = None
    phone_national: str | None = None
    phone_region: str | None = None
    phone_line_type: str | None = None
    phone_valid: bool | None = None
    website_url: str | None = None
    website_kind: str = "none"
    website_domain: str | None = None
    rating: float | None = None
    review_count: int | None = None
    price_level: str | None = None
    status_text: str | None = None
    plus_code: str | None = None
    timezone: str | None = None
    description: str | None = None
    maps_url: str | None = None
    reservation_url: str | None = None
    order_url: str | None = None
    menu_url: str | None = None
    thumbnail_url: str | None = None
    hours: Hours | None = None
    attributes: Attributes = field(default_factory=dict)
    last_source: str
    seen_count: int = 1
    detail_checked_at: datetime | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    updated_at: datetime

    def has_google_id(self) -> bool:
        """Whether any of ``place_id``, ``cid`` or ``data_id`` is known."""
        return self.place_id is not None or self.cid is not None or self.data_id is not None


BUSINESS_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(BusinessRecord))
"""Every column a ``BusinessRecord`` carries, in declaration order."""


def categories_lc(rec: BusinessRecord) -> tuple[str, ...]:
    """Lower-cased distinct categories plus the primary category (stored ``categories_lc``)."""
    values = [*rec.categories]
    if rec.primary_category is not None:
        values.append(rec.primary_category)
    return tuple(dict.fromkeys(v.lower() for v in values))


def search_text(rec: BusinessRecord) -> str:
    """Same expression as the generated ``business.search_text`` column."""
    return " ".join((rec.name, rec.address_full or "", rec.primary_category or "")).lower()
