"""Job specification, progress and lifecycle (01-contracts.md section 3.6)."""

from typing import Self

from pydantic import Field, field_validator, model_validator

from leadatlas.domain.base import (
    CountryCode,
    DomainModel,
    LanguageCode,
    NonEmptyStr,
    NonNegativeInt,
    UtcDatetime,
)
from leadatlas.domain.enums import CollectMode, EnrichMode, JobStage, JobStatus, StopReason
from leadatlas.domain.ids import JobId, UserId
from leadatlas.domain.models.collect import SaturationThreshold
from leadatlas.domain.models.geo import CityLocation, GeoArea, LocationSpec

MIN_KEYWORDS = 1
MAX_KEYWORDS = 20
MIN_KEYWORD_LEN = 2
MAX_KEYWORD_LEN = 120

MIN_CELL_KM = 0.2
MAX_CELL_KM = 50.0
MAX_GRID_DEPTH = 8
MAX_GRID_CELLS = 5000

STATUSES_WITH_STOP_REASON = frozenset({JobStatus.PARTIAL, JobStatus.CANCELLED})


class GridOptions(DomainModel):
    """Tuning of the adaptive search grid."""

    initial_cell_km: float | None = Field(
        default=None,
        ge=MIN_CELL_KM,
        le=MAX_CELL_KM,
        allow_inf_nan=False,
        description="None derives it from area size",
    )
    max_depth: int = Field(default=4, ge=0, le=MAX_GRID_DEPTH)
    saturation_threshold: int = SaturationThreshold
    strict_clip: bool = True
    max_cells: int = Field(
        default=400, ge=1, le=MAX_GRID_CELLS, description="per (job, keyword), children included"
    )


class JobSpec(DomainModel):
    """What a job searches for and how.

    ``keywords`` are stripped and deduplicated in order; 1..20 remain, each 2..120 characters.
    """

    name: NonEmptyStr
    keywords: tuple[str, ...]
    location: LocationSpec
    country_code: CountryCode | None = Field(
        default=None, description="hint for radius and bbox locations"
    )
    language: LanguageCode = "en"
    collect_mode: CollectMode = CollectMode.HYBRID
    enrich_mode: EnrichMode = EnrichMode.KEY_PAGES
    verify_emails: bool = True
    detect_tech: bool = True
    max_results: int | None = Field(default=None, ge=1)
    max_duration_s: int = Field(default=3600, ge=1)
    grid: GridOptions = GridOptions()
    score_profile: NonEmptyStr = "default"

    @field_validator("keywords", mode="after")
    @classmethod
    def _normalize_keywords(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        stripped = tuple(keyword.strip() for keyword in value)
        for keyword in stripped:
            if not MIN_KEYWORD_LEN <= len(keyword) <= MAX_KEYWORD_LEN:
                msg = (
                    f"keyword {keyword!r} must be {MIN_KEYWORD_LEN}..{MAX_KEYWORD_LEN} "
                    "characters after stripping"
                )
                raise ValueError(msg)
        unique = tuple(dict.fromkeys(stripped))
        if not MIN_KEYWORDS <= len(unique) <= MAX_KEYWORDS:
            msg = f"need {MIN_KEYWORDS}..{MAX_KEYWORDS} distinct keywords, got {len(unique)}"
            raise ValueError(msg)
        return unique

    @model_validator(mode="after")
    def _check_country(self) -> Self:
        loc = self.location
        if (
            isinstance(loc, CityLocation)
            and loc.country_code is not None
            and self.country_code is not None
            and loc.country_code != self.country_code
        ):
            msg = f"country_code {self.country_code} conflicts with the city's {loc.country_code}"
            raise ValueError(msg)
        return self


class Progress(DomainModel):
    """Counters of a running job; every count is non-negative."""

    stage: JobStage
    cells_total: NonNegativeInt = 0
    cells_done: NonNegativeInt = 0
    cells_blocked: NonNegativeInt = 0
    cells_truncated: NonNegativeInt = Field(default=0, description="saturated but not split")
    places_found: NonNegativeInt = Field(default=0, description="unique in this job")
    places_new: NonNegativeInt = Field(default=0, description="not seen in any earlier job")
    details_total: NonNegativeInt = 0
    details_done: NonNegativeInt = 0
    websites_total: NonNegativeInt = 0
    websites_done: NonNegativeInt = 0
    updated_at: UtcDatetime


class Job(DomainModel):
    """A job and its current state.

    ``stop_reason`` is set exactly when the status is ``PARTIAL`` or ``CANCELLED``;
    ``error`` is set exactly when the status is ``FAILED``.
    """

    id: JobId
    spec: JobSpec
    status: JobStatus
    stop_reason: StopReason | None = None
    error: str | None = None
    progress: Progress
    area: GeoArea | None = Field(default=None, description="stored after planning")
    created_by: UserId | None = None
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _check_status_fields(self) -> Self:
        needs_reason = self.status in STATUSES_WITH_STOP_REASON
        if needs_reason != (self.stop_reason is not None):
            msg = f"stop_reason must be set iff status is partial or cancelled (got {self.status})"
            raise ValueError(msg)
        if (self.status is JobStatus.FAILED) != (self.error is not None):
            msg = f"error must be set iff status is failed (got {self.status})"
            raise ValueError(msg)
        return self


class PlanEstimate(DomainModel):
    """Cost estimate shown before a job starts; ``low <= high``."""

    cells: int = Field(ge=0)
    searches: int = Field(ge=0, description="cells * keywords, before any split")
    est_duration_s_low: int = Field(ge=0)
    est_duration_s_high: int = Field(ge=0)
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check_bounds(self) -> Self:
        if self.est_duration_s_low > self.est_duration_s_high:
            msg = "est_duration_s_low must not exceed est_duration_s_high"
            raise ValueError(msg)
        return self
