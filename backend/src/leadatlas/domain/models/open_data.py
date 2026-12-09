"""Open-data places (Overture Maps) and the combined lead board that lists them with Google leads.

Open-data places are kept apart from ``business``: they have no ratings or reviews, are replaced
wholesale on every import, and losing the source must not touch collected leads.
"""

from enum import StrEnum
from typing import Self

from pydantic import Field, field_validator, model_validator

from leadatlas.domain.base import DomainModel, NonEmptyStr
from leadatlas.domain.dhaka_areas import area_by_key
from leadatlas.domain.models.contact import PhoneNumber
from leadatlas.domain.models.geo import GeoPoint

BOARD_PAGE_MAX = 200
EXCLUDED_NAME_MAX = 60


class OpenSource(StrEnum):
    """Which open dataset a place came from."""

    OVERTURE = "overture"
    OSM = "osm"


class OpenPlace(DomainModel):
    """One business from an open dataset. Unknown values are ``None``, never placeholders."""

    source_id: NonEmptyStr
    source: OpenSource = OpenSource.OVERTURE
    name: NonEmptyStr
    category: str | None = None
    category_path: str | None = Field(default=None, description="space separated, general first")
    address: str | None = None
    location: GeoPoint
    phone: PhoneNumber | None = None
    email: str | None = None
    website_url: str | None = None
    social_url: str | None = None
    confidence: float | None = Field(
        default=None, ge=0.0, le=1.0, allow_inf_nan=False, description="None when not stated"
    )


class LeadSourceFilter(StrEnum):
    """Which source the board lists."""

    ALL = "all"
    GOOGLE = "google"
    OVERTURE = "overture"
    OSM = "osm"


class LeadBoardSort(StrEnum):
    """Board order. ``PRIORITY`` puts mobile numbers without a website first.

    ``DISTANCE`` is from ``LeadBoardQuery.reference``; without one it is ``PRIORITY``.
    """

    PRIORITY = "priority"
    REVIEWS = "reviews"
    RATING = "rating"
    DISTANCE = "distance"


class LeadBoardQuery(DomainModel):
    """Filters and paging of the combined board."""

    source: LeadSourceFilter = LeadSourceFilter.ALL
    text: str | None = Field(default=None, max_length=120, description="name or address")
    category: str | None = Field(
        default=None, max_length=120, description="what the person typed; see category_search"
    )
    only: str | None = Field(default=None, max_length=120, description="one exact category")
    areas: tuple[str, ...] = Field(
        default=(), max_length=3, description="keys of dhaka_areas; a lead in any of them"
    )
    has_phone: bool = False
    has_email: bool = False
    has_website: bool = False
    no_website: bool = False
    mobile_only: bool = Field(default=False, description="the phone is a mobile")
    has_social: bool = Field(default=False, description="a social page is known")
    min_rating: float | None = Field(default=None, ge=0.0, le=5.0, allow_inf_nan=False)
    min_reviews: int | None = Field(default=None, ge=0, le=1_000_000)
    exclude: tuple[str, ...] = Field(
        default=(), max_length=5, description="names to leave out; each is part of a name"
    )
    near_lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    near_lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    min_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="open data only; hides known values below it, never an unknown one",
    )
    sort: LeadBoardSort = LeadBoardSort.PRIORITY
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=BOARD_PAGE_MAX)

    @field_validator("areas", mode="before")
    @classmethod
    def _split_areas(cls, value: object) -> object:
        """A link carries the keys as one comma-separated value."""
        if isinstance(value, str):
            return tuple(key.strip() for key in value.split(",") if key.strip())
        return value

    @field_validator("exclude", mode="before")
    @classmethod
    def _split_names(cls, value: object) -> object:
        """A link carries the names as one comma-separated value."""
        if isinstance(value, str):
            return tuple(name for name in value.split(","))
        return value

    @field_validator("exclude")
    @classmethod
    def _clean_names(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        names = tuple(dict.fromkeys(" ".join(n.split()) for n in value if n.strip()))
        if any(len(name) > EXCLUDED_NAME_MAX for name in names):
            msg = f"a name to leave out is longer than {EXCLUDED_NAME_MAX} characters"
            raise ValueError(msg)
        return names

    @field_validator("areas")
    @classmethod
    def _known_areas(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [key for key in value if area_by_key(key) is None]
        if unknown:
            msg = f"unknown area: {', '.join(unknown)}"
            raise ValueError(msg)
        return tuple(dict.fromkeys(value))

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.near_lat is None) != (self.near_lng is None):
            msg = "near_lat and near_lng go together"
            raise ValueError(msg)
        if self.has_website and self.no_website:
            msg = "has_website and no_website exclude each other"
            raise ValueError(msg)
        return self

    @property
    def reference(self) -> tuple[float, float] | None:
        """Where distances are measured from: the given point, else the first area's centre."""
        if self.near_lat is not None and self.near_lng is not None:
            return self.near_lat, self.near_lng
        first = area_by_key(self.areas[0]) if self.areas else None
        return (first.lat, first.lng) if first else None


class LeadBoardRow(DomainModel):
    """One lead on the board. ``score`` is set for Google leads, ``confidence`` for open data."""

    source: LeadSourceFilter
    key: str
    name: str
    category: str | None = None
    address: str | None = None
    location: GeoPoint | None = None
    phone: str | None = None
    phone_type: str | None = None
    email: str | None = None
    website_url: str | None = None
    has_own_site: bool = False
    social_url: str | None = None
    map_url: str | None = None
    rating: float | None = None
    review_count: int | None = None
    score: int | None = None
    confidence: float | None = None
    also_in_overture: bool = False
    also_in_osm: bool = False
    score_reasons: tuple[str, ...] = ()
    distance_km: float | None = Field(default=None, description="from the query's reference")


class CategoryCount(DomainModel):
    """How many matching leads carry one category."""

    name: str
    count: int


class LeadBoardPage(DomainModel):
    """One page and the counts over everything that matches the filters."""

    rows: tuple[LeadBoardRow, ...]
    total: int
    with_phone: int
    with_email: int
    no_website: int
    categories: tuple[CategoryCount, ...] = Field(
        default=(), description="most common first, ignoring ``only``"
    )
