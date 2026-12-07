"""Block signals and collection results (01-contracts.md section 3.4)."""

from pydantic import Field

from leadatlas.domain.base import (
    CountryCode,
    Counts,
    DomainModel,
    LanguageCode,
    UtcDatetime,
)
from leadatlas.domain.enums import BlockKind
from leadatlas.domain.models.geo import Cell
from leadatlas.domain.models.place import Place

MIN_SATURATION_THRESHOLD = 1
MAX_SATURATION_THRESHOLD = 200
"""Bounds of a saturation threshold; spike S1 saw a per-search cap of 145, 200 is the cell cap."""

DEFAULT_SATURATION_THRESHOLD = 100

SaturationThreshold = Field(
    default=DEFAULT_SATURATION_THRESHOLD,
    ge=MIN_SATURATION_THRESHOLD,
    le=MAX_SATURATION_THRESHOLD,
    description="unique results at which a naturally ended search counts as capped",
)

FallbackHits = Counts
"""Field name mapped to how often a non-primary parser path won, read-only."""


class BlockSignal(DomainModel):
    """Evidence that a target is refusing us."""

    kind: BlockKind
    target: str = Field(description='rate-limit / breaker key, e.g. "google.search"')
    detail: str | None = Field(default=None, description="short machine code, never content")
    observed_at: UtcDatetime


class CellQuery(DomainModel):
    """One search of one keyword over one cell."""

    keyword: str
    cell: Cell
    language: LanguageCode = "en"
    country_code: CountryCode | None = None
    max_results: int | None = Field(default=None, ge=0, description="remaining job budget")
    saturation_threshold: int = SaturationThreshold


class CollectResult(DomainModel):
    """Everything one search gathered, including partial results when ``block`` is set."""

    places: tuple[Place, ...]
    saturated: bool = Field(description="the search was capped; rule in 01-contracts.md §6")
    pages_fetched: int = Field(ge=0)
    block: BlockSignal | None = None
    warnings: tuple[str, ...] = ()
    fallback_hits: FallbackHits = Field(default_factory=dict, validate_default=True)


class DetailResult(DomainModel):
    """A place after a detail lookup; unchanged when blocked or nothing was found."""

    place: Place
    filled: frozenset[str] = Field(
        default=frozenset(), description="names of the fields that were filled"
    )
    block: BlockSignal | None = None
    warnings: tuple[str, ...] = ()
    fallback_hits: FallbackHits = Field(default_factory=dict, validate_default=True)


class ParseResult(DomainModel):
    """Places parsed from one raw payload, with parser diagnostics."""

    places: tuple[Place, ...]
    raw_count: int = Field(default=0, ge=0, description="raw items in the located container")
    warnings: tuple[str, ...] = ()
    fallback_hits: FallbackHits = Field(default_factory=dict, validate_default=True)
