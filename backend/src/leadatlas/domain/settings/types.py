"""Small value types used by settings (01-contracts.md section 7)."""

from collections.abc import Mapping
from typing import Annotated, Self

from pydantic import Field, PositiveFloat, PositiveInt, model_validator

from leadatlas.domain.base import FREEZE_MAPPING, MAPPING_AS_DICT, DomainModel

Fraction = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
"""A share in 0..1."""

FillThresholds = Annotated[Mapping[str, Fraction], FREEZE_MAPPING, MAPPING_AS_DICT]
"""Field name mapped to the minimum share of places that must have it."""


class IntRange(DomainModel):
    """An inclusive integer range with ``0 <= min <= max``."""

    min: int = Field(ge=0)
    max: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.min > self.max:
            msg = f"min ({self.min}) must not exceed max ({self.max})"
            raise ValueError(msg)
        return self


class FloatRange(DomainModel):
    """An inclusive range of non-negative floats with ``min <= max``."""

    min: float = Field(ge=0.0, allow_inf_nan=False)
    max: float = Field(ge=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.min > self.max:
            msg = f"min ({self.min}) must not exceed max ({self.max})"
            raise ValueError(msg)
        return self


class CrawlBudget(DomainModel):
    """Wall-clock budget for crawling one site, per enrich mode, in seconds.

    ``HOMEPAGE`` crawls use the ``key_pages`` value.
    """

    key_pages: PositiveInt = 60
    deep: PositiveInt = 120


class EnrichSeconds(DomainModel):
    """Estimated seconds to crawl one site, per enrich mode."""

    homepage: PositiveFloat = 2.0
    key_pages: PositiveFloat = 6.0
    deep: PositiveFloat = 15.0


class TokenBucketSpec(DomainModel):
    """An optional token bucket for one rate-limit target class."""

    capacity: PositiveInt
    refill_per_s: PositiveFloat


DEFAULT_CRITICAL_FILL: Mapping[str, float] = {
    "name": 1.0,
    "ids": 1.0,
    "location": 0.95,
    "primary_category": 0.90,
    "address.full": 0.85,
}
DEFAULT_IMPORTANT_FILL: Mapping[str, float] = {
    "rating": 0.60,
    "review_count": 0.60,
    "phone_raw": 0.30,
    "website_url": 0.25,
}


class CanaryFill(DomainModel):
    """Canary fill-rate thresholds: missing a critical one fails, an important one warns."""

    critical: FillThresholds = Field(
        default_factory=lambda: dict(DEFAULT_CRITICAL_FILL), validate_default=True
    )
    important: FillThresholds = Field(
        default_factory=lambda: dict(DEFAULT_IMPORTANT_FILL), validate_default=True
    )
