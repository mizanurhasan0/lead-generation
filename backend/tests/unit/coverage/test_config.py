"""``CoverageSettings`` mirrors the application settings (no dead configuration)."""

from dataclasses import fields

from leadatlas.coverage import CoverageSettings
from leadatlas.domain import EnrichSeconds, FloatRange, IntRange, Settings


def test_defaults_match_the_application_settings() -> None:
    settings = Settings()
    assert CoverageSettings.from_settings(settings) == CoverageSettings()


def test_from_settings_copies_every_field() -> None:
    settings = Settings(
        nominatim_base_url="https://geo.test",
        nominatim_contact="ops@example.com",
        nominatim_timeout_s=4.0,
        http_user_agent="LeadAtlas/9",
        geocode_cache_ttl_s=60,
        coverage_max_area_km2=5_000.0,
        coverage_warn_area_km2=1_000.0,
        coverage_target_cells_per_side=4,
        coverage_cell_km_min=0.6,
        coverage_cell_km_max=10.0,
        coverage_min_cell_m=250.0,
        warn_searches_without_proxy=10,
        site_concurrency=8,
        est_search_s_fast=FloatRange(min=1.0, max=2.0),
        est_search_s_browser=FloatRange(min=3.0, max=4.0),
        est_places_per_search=IntRange(min=1, max=2),
        est_detail_fraction=FloatRange(min=0.1, max=0.2),
        est_detail_s_per_place=0.25,
        est_split_factor_high=2.0,
        est_site_fraction=0.5,
        est_site_s=EnrichSeconds(homepage=1.0, key_pages=2.0, deep=3.0),
    )
    copied = CoverageSettings.from_settings(settings)
    for field in fields(CoverageSettings):
        assert getattr(copied, field.name) == getattr(settings, field.name), field.name
    assert copied != CoverageSettings()
