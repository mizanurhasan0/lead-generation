"""Open-data places (Overture Maps) and the combined lead board that lists them with Google leads.

Open-data places are kept apart from ``business``: they have no ratings or reviews, are replaced
wholesale on every import, and losing the source must not touch collected leads.
"""

from enum import StrEnum

from pydantic import Field

from leadatlas.domain.base import DomainModel, NonEmptyStr
from leadatlas.domain.models.contact import PhoneNumber
from leadatlas.domain.models.geo import GeoPoint

BOARD_PAGE_MAX = 200


class OpenPlace(DomainModel):
    """One business from an open dataset. Unknown values are ``None``, never placeholders."""

    source_id: NonEmptyStr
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


class LeadBoardSort(StrEnum):
    """Board order. ``PRIORITY`` puts mobile numbers without a website first."""

    PRIORITY = "priority"
    REVIEWS = "reviews"
    RATING = "rating"


class LeadBoardQuery(DomainModel):
    """Filters and paging of the combined board."""

    source: LeadSourceFilter = LeadSourceFilter.ALL
    text: str | None = Field(default=None, max_length=120, description="name or address")
    category: str | None = Field(
        default=None, max_length=120, description="what the person typed; see category_search"
    )
    only: str | None = Field(default=None, max_length=120, description="one exact category")
    has_phone: bool = False
    has_email: bool = False
    no_website: bool = False
    min_confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="open data only; hides known values below it, never an unknown one",
    )
    sort: LeadBoardSort = LeadBoardSort.PRIORITY
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=BOARD_PAGE_MAX)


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
    score_reasons: tuple[str, ...] = ()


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
