import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from leadatlas import __version__
from leadatlas.domain import (
    CanaryFill,
    EnrichSeconds,
    FloatRange,
    GeoPoint,
    IntRange,
    Settings,
    TokenBucketSpec,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("LEADATLAS_"):
            monkeypatch.delenv(name)


def test_maps_defaults_follow_spikes() -> None:
    s = Settings()
    assert s.maps_browser_mode == "headed_offscreen"
    assert s.maps_fast_transport == "auto"
    assert s.maps_fast_user_agent is None
    assert s.maps_google_origin == "https://www.google.com"
    assert s.maps_scroll_data_source == "network"
    assert s.maps_saturation_min_in_cell == 1
    assert s.maps_max_payload_chars == 8_000_000


def test_coverage_enrich_storage_defaults() -> None:
    s = Settings()
    assert s.nominatim_base_url == "https://nominatim.openstreetmap.org"
    assert s.nominatim_contact is None
    assert s.geocode_cache_ttl_s == 15_552_000
    assert s.est_search_s_fast == FloatRange(min=3.0, max=18.0)
    assert s.est_places_per_search == IntRange(min=15, max=60)
    assert s.est_site_s == EnrichSeconds(homepage=2, key_pages=6, deep=15)
    assert s.site_user_agent == f"Mozilla/5.0 (compatible; LeadAtlas/{__version__})"
    assert s.fetch_allowed_ports == {80, 443, 8080, 8443}
    assert s.crawl_respect_robots is True
    assert s.website_failure_ttl_s == 86_400
    assert (s.db_pool_size, s.lead_count_cap, s.audit_retention_days) == (10, 10_000, 365)
    assert s.db_connect_timeout_s == 10.0
    assert s.secret_key_previous == ()


def test_jobs_and_export_defaults() -> None:
    s = Settings()
    assert (s.job_concurrency, s.aux_task_concurrency, s.block_max_wait_s) == (1, 2, 600)
    assert s.canary_center == GeoPoint(lat=40.7580, lng=-73.9855)
    assert s.canary_min_fill.critical["location"] == 0.95
    assert s.canary_min_fill.important["website_url"] == 0.25
    assert s.rate_buckets == {}
    assert s.log_level == "INFO"
    assert s.export_dir == Path("data/exports")
    assert (s.export_ttl_s, s.cli_embedded_worker) == (604_800, True)


def test_group_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEADATLAS_MAPS_BROWSER_MODE", "headed")
    monkeypatch.setenv("LEADATLAS_RATE_BUCKETS", '{"site": {"capacity": 5, "refill_per_s": 0.5}}')
    monkeypatch.setenv("LEADATLAS_CANARY_CENTER", '{"lat": 23.8, "lng": 90.4}')
    monkeypatch.setenv("LEADATLAS_PROXIES", '["http://u:p@proxy:8080"]')
    monkeypatch.setenv("LEADATLAS_AUDIT_RETENTION_DAYS", "null")
    s = Settings()
    assert s.maps_browser_mode == "headed"
    assert s.rate_buckets["site"] == TokenBucketSpec(capacity=5, refill_per_s=0.5)
    assert s.canary_center.lat == 23.8
    assert s.proxies[0].get_secret_value() == "http://u:p@proxy:8080"
    assert "u:p" not in repr(s)
    assert s.audit_retention_days is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LEADATLAS_MAPS_BROWSER_MODE", "headless"),
        ("LEADATLAS_MAPS_FAST_TRANSPORT", "curl"),
        ("LEADATLAS_FETCH_ALLOWED_PORTS", "[0]"),
        ("LEADATLAS_COVERAGE_CELL_KM_MIN", "30"),
        ("LEADATLAS_COVERAGE_WARN_AREA_KM2", "300000"),
        ("LEADATLAS_EST_DETAIL_FRACTION", '{"min": 0.5, "max": 1.5}'),
        ("LEADATLAS_EST_SEARCH_S_FAST", '{"min": 5, "max": 1}'),
        ("LEADATLAS_NOMINATIM_BASE_URL", "ftp://x"),
        ("LEADATLAS_CANARY_ZOOM", "22"),
        ("LEADATLAS_CANARY_MAX_FALLBACK_RATIO", "1.5"),
        ("LEADATLAS_LOG_LEVEL", "TRACE"),
        ("LEADATLAS_CRAWL_BLIND_PROBES", "-1"),
    ],
)
def test_group_values_rejected(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()


def test_canary_fill_thresholds_are_fractions() -> None:
    assert CanaryFill(critical={"name": 1.0}, important={}).critical == {"name": 1.0}
    with pytest.raises(ValidationError):
        CanaryFill(critical={"name": 1.1})
    with pytest.raises(ValidationError):
        FloatRange(min=-1, max=1)
