"""A business record as parsed from Google Maps, before persistence (01-contracts.md 3.2)."""

from collections.abc import Mapping
from typing import Annotated

from pydantic import Field

from leadatlas.domain.base import (
    FREEZE_MAPPING,
    MAPPING_AS_DICT,
    CountryCode,
    DomainModel,
    NonEmptyStr,
    UtcDatetime,
)
from leadatlas.domain.enums import PlaceSource, Weekday
from leadatlas.domain.models.geo import GeoPoint

MAX_RATING = 5.0

OpeningHours = Annotated[Mapping[Weekday, tuple[str, ...]], FREEZE_MAPPING, MAPPING_AS_DICT]
"""Raw opening-slot texts per weekday, read-only."""

PlaceAttributes = Annotated[Mapping[str, tuple[str, ...]], FREEZE_MAPPING, MAPPING_AS_DICT]
""""About" groups mapped to their enabled options, read-only."""


class PlaceIds(DomainModel):
    """The Google identifiers known for a place; any of them may be unknown."""

    place_id: NonEmptyStr | None = Field(default=None, description='"ChIJ..." form')
    cid: NonEmptyStr | None = Field(default=None, description="decimal string")
    data_id: NonEmptyStr | None = Field(default=None, description='"0x...:0x..." form')

    def dedup_key(self) -> str | None:
        """Return the strongest known id with a type prefix, or ``None`` when none is known.

        Precedence: ``pid:<place_id>``, then ``cid:<cid>``, then ``did:<data_id>``.
        """
        if self.place_id is not None:
            return f"pid:{self.place_id}"
        if self.cid is not None:
            return f"cid:{self.cid}"
        if self.data_id is not None:
            return f"did:{self.data_id}"
        return None


class Address(DomainModel):
    """A postal address; every part may be unknown."""

    full: str | None = None
    street: str | None = None
    city: str | None = None
    postal_code: str | None = None
    region: str | None = None
    country_code: CountryCode | None = None


class Place(DomainModel):
    """One business listing parsed from Google Maps. ``name`` is the only required content."""

    ids: PlaceIds
    name: NonEmptyStr
    primary_category: str | None = None
    categories: tuple[str, ...] = ()
    address: Address = Address()
    location: GeoPoint | None = None
    phone_raw: str | None = Field(default=None, description="as shown by Google, not normalized")
    website_url: str | None = Field(default=None, description="unwrapped from Google redirects")
    rating: float | None = Field(default=None, ge=0.0, le=MAX_RATING, allow_inf_nan=False)
    review_count: int | None = Field(default=None, ge=0)
    price_level: str | None = None
    hours: OpeningHours | None = Field(default=None, description="{} means known to be empty")
    status_text: str | None = None
    plus_code: str | None = None
    timezone: str | None = None
    description: str | None = None
    maps_url: str | None = None
    reservation_url: str | None = None
    order_url: str | None = None
    menu_url: str | None = None
    thumbnail_url: str | None = None
    attributes: PlaceAttributes = Field(default_factory=dict, validate_default=True)
    source: PlaceSource
    fetched_at: UtcDatetime
