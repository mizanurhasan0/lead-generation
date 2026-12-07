"""Coverage configuration, built once in ``bootstrap.py`` (coverage never reads the environment)."""

from dataclasses import dataclass, field

from leadatlas.domain import EnrichSeconds, FloatRange, IntRange, Settings
from leadatlas.domain.settings.core import CoreSettings
from leadatlas.domain.settings.coverage import CoverageSettings as CoverageSettingsGroup

_DEFAULTS = CoverageSettingsGroup()
_CORE_DEFAULTS = CoreSettings()


@dataclass(frozen=True, slots=True)
class CoverageSettings:
    """Tunables read by ``coverage``; names and defaults match 01-contracts.md section 7.

    ``http_user_agent`` and ``site_concurrency`` are core settings that the geocoder and the
    plan estimate also need.
    """

    nominatim_base_url: str = _DEFAULTS.nominatim_base_url
    nominatim_contact: str | None = _DEFAULTS.nominatim_contact
    nominatim_timeout_s: float = _DEFAULTS.nominatim_timeout_s
    http_user_agent: str = _CORE_DEFAULTS.http_user_agent
    geocode_cache_ttl_s: int = _DEFAULTS.geocode_cache_ttl_s
    coverage_max_area_km2: float = _DEFAULTS.coverage_max_area_km2
    coverage_warn_area_km2: float = _DEFAULTS.coverage_warn_area_km2
    coverage_target_cells_per_side: int = _DEFAULTS.coverage_target_cells_per_side
    coverage_cell_km_min: float = _DEFAULTS.coverage_cell_km_min
    coverage_cell_km_max: float = _DEFAULTS.coverage_cell_km_max
    coverage_min_cell_m: float = _DEFAULTS.coverage_min_cell_m
    warn_searches_without_proxy: int = _DEFAULTS.warn_searches_without_proxy
    site_concurrency: int = _CORE_DEFAULTS.site_concurrency
    est_search_s_fast: FloatRange = _DEFAULTS.est_search_s_fast
    est_search_s_browser: FloatRange = _DEFAULTS.est_search_s_browser
    est_places_per_search: IntRange = _DEFAULTS.est_places_per_search
    est_detail_fraction: FloatRange = _DEFAULTS.est_detail_fraction
    est_detail_s_per_place: float = _DEFAULTS.est_detail_s_per_place
    est_split_factor_high: float = _DEFAULTS.est_split_factor_high
    est_site_fraction: float = _DEFAULTS.est_site_fraction
    est_site_s: EnrichSeconds = field(default_factory=lambda: _DEFAULTS.est_site_s)

    @classmethod
    def from_settings(cls, settings: Settings) -> "CoverageSettings":
        """Copy the coverage-relevant values out of the application settings."""
        return cls(
            nominatim_base_url=settings.nominatim_base_url,
            nominatim_contact=settings.nominatim_contact,
            nominatim_timeout_s=settings.nominatim_timeout_s,
            http_user_agent=settings.http_user_agent,
            geocode_cache_ttl_s=settings.geocode_cache_ttl_s,
            coverage_max_area_km2=settings.coverage_max_area_km2,
            coverage_warn_area_km2=settings.coverage_warn_area_km2,
            coverage_target_cells_per_side=settings.coverage_target_cells_per_side,
            coverage_cell_km_min=settings.coverage_cell_km_min,
            coverage_cell_km_max=settings.coverage_cell_km_max,
            coverage_min_cell_m=settings.coverage_min_cell_m,
            warn_searches_without_proxy=settings.warn_searches_without_proxy,
            site_concurrency=settings.site_concurrency,
            est_search_s_fast=settings.est_search_s_fast,
            est_search_s_browser=settings.est_search_s_browser,
            est_places_per_search=settings.est_places_per_search,
            est_detail_fraction=settings.est_detail_fraction,
            est_detail_s_per_place=settings.est_detail_s_per_place,
            est_split_factor_high=settings.est_split_factor_high,
            est_site_fraction=settings.est_site_fraction,
            est_site_s=settings.est_site_s,
        )
