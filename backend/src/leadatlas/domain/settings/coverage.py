"""Coverage settings: geocoding, grid sizing and plan estimates (01 §7.3, 03 section C)."""

from typing import Self

from pydantic import BaseModel, Field, PositiveFloat, PositiveInt, model_validator

from leadatlas.domain.settings.types import EnrichSeconds, FloatRange, Fraction, IntRange


class CoverageSettings(BaseModel):
    """Tunables of the ``coverage`` module."""

    nominatim_base_url: str = Field(
        default="https://nominatim.openstreetmap.org", pattern=r"^https?://\S+$"
    )
    nominatim_contact: str | None = Field(default=None, min_length=1)
    nominatim_timeout_s: PositiveFloat = 10.0
    geocode_cache_ttl_s: PositiveInt = 15_552_000
    coverage_max_area_km2: PositiveFloat = 200_000.0
    coverage_warn_area_km2: PositiveFloat = 10_000.0
    coverage_target_cells_per_side: PositiveInt = 3
    coverage_cell_km_min: PositiveFloat = 0.5
    coverage_cell_km_max: PositiveFloat = 20.0
    coverage_min_cell_m: PositiveFloat = 200.0
    warn_searches_without_proxy: PositiveInt = 50
    est_search_s_fast: FloatRange = FloatRange(min=3.0, max=18.0)
    est_search_s_browser: FloatRange = FloatRange(min=12.0, max=36.0)
    est_places_per_search: IntRange = IntRange(min=15, max=60)
    est_detail_fraction: FloatRange = FloatRange(min=0.2, max=0.7)
    est_detail_s_per_place: PositiveFloat = 0.5
    est_split_factor_high: float = Field(default=3.0, ge=1.0, allow_inf_nan=False)
    est_site_fraction: Fraction = 0.6
    est_site_s: EnrichSeconds = EnrichSeconds()

    @model_validator(mode="after")
    def _check_coverage_bounds(self) -> Self:
        if self.coverage_cell_km_min > self.coverage_cell_km_max:
            msg = "coverage_cell_km_min must not exceed coverage_cell_km_max"
            raise ValueError(msg)
        if self.coverage_warn_area_km2 > self.coverage_max_area_km2:
            msg = "coverage_warn_area_km2 must not exceed coverage_max_area_km2"
            raise ValueError(msg)
        if self.est_detail_fraction.max > 1.0:
            msg = "est_detail_fraction must lie within 0..1"
            raise ValueError(msg)
        return self
