"""Read-side query models used by repository ports (01-contracts.md 3.7, 05-storage.md 8.1)."""

from typing import Annotated, Self

from pydantic import Field, StringConstraints, model_validator

from leadatlas.domain.base import CountryCode, DomainModel, NonEmptyStr, UtcDatetime
from leadatlas.domain.enums import Cms, LeadSort, PhoneLineType, Pixel, WebsiteKind
from leadatlas.domain.ids import BusinessId, JobId
from leadatlas.domain.models.geo import BBox
from leadatlas.domain.models.lead import MAX_SCORE
from leadatlas.domain.models.place import MAX_RATING

DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 200
MAX_BUSINESS_IDS = 1000
MIN_QUERY_LEN = 2
MAX_QUERY_LEN = 100

SearchText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=MIN_QUERY_LEN, max_length=MAX_QUERY_LEN),
]
"""Free-text lead search, 2..100 characters after stripping."""


class LeadFilter(DomainModel):
    """Which leads to read and in which order; ``None`` fields do not filter, set ones are AND-ed.

    ``sort=DISTANCE`` needs ``job_id``. "Any of" sets must not be empty.

    ``in_area`` is a property of a job result. With ``job_id`` it selects that job's in-area (or
    out-of-area) results. Without ``job_id`` it spans every job a lead is linked to (W2-3):
    ``True`` selects leads that are in area for at least one linked job, ``False`` selects leads
    that have at least one link and are in area for none. A lead with no link at all is unknown
    and matches neither. The read ``LeadView`` then still carries ``in_area = None``.
    """

    job_id: JobId | None = None
    business_ids: frozenset[BusinessId] | None = Field(
        default=None, min_length=1, max_length=MAX_BUSINESS_IDS
    )
    q: SearchText | None = None
    country: CountryCode | None = None
    city: NonEmptyStr | None = None
    category: NonEmptyStr | None = None
    has_email: bool | None = None
    has_verified_email: bool | None = None
    has_phone: bool | None = None
    phone_line_type: frozenset[PhoneLineType] | None = Field(default=None, min_length=1)
    has_website: bool | None = None
    website_kind: frozenset[WebsiteKind] | None = Field(default=None, min_length=1)
    has_social: bool | None = None
    min_rating: float | None = Field(default=None, ge=0.0, le=MAX_RATING, allow_inf_nan=False)
    min_reviews: int | None = Field(default=None, ge=0)
    min_score: int | None = Field(default=None, ge=0, le=MAX_SCORE)
    score_profile: NonEmptyStr | None = None
    has_pixels: bool | None = None
    pixels: frozenset[Pixel] | None = Field(default=None, min_length=1)
    cms: frozenset[Cms] | None = Field(default=None, min_length=1)
    in_area: bool | None = None
    bbox: BBox | None = None
    seen_after: UtcDatetime | None = None
    sort: LeadSort = LeadSort.LAST_SEEN
    descending: bool | None = Field(default=None, description="None = the sort's default")

    @model_validator(mode="after")
    def _check_job_scope(self) -> Self:
        if self.job_id is None and self.sort is LeadSort.DISTANCE:
            msg = "sorting by distance needs job_id"
            raise ValueError(msg)
        return self


class PageRequest(DomainModel):
    """Keyset pagination request: up to ``limit`` items after the opaque ``cursor``."""

    limit: int = Field(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT)
    cursor: str | None = None
    with_total: bool = Field(default=False, description="honoured only when cursor is None")


class Page[T](DomainModel):
    """One page of results; ``next_cursor`` is ``None`` on the last page.

    ``total`` is ``None`` when not requested or not available; ``total_is_lower_bound`` means the
    true count exceeds ``total``.
    """

    items: tuple[T, ...]
    next_cursor: str | None = None
    total: int | None = Field(default=None, ge=0)
    total_is_lower_bound: bool = False

    @model_validator(mode="after")
    def _check_total(self) -> Self:
        if self.total_is_lower_bound and self.total is None:
            msg = "total_is_lower_bound needs a total"
            raise ValueError(msg)
        return self
