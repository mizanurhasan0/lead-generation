import os

import pytest
from pydantic import SecretStr, ValidationError

from leadatlas import __version__
from leadatlas.domain import ConfigError, FailureCause, Settings
from leadatlas.domain.settings import DEFAULT_BREAKER_COOLDOWN_S, CrawlBudget, IntRange


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("LEADATLAS_"):
            monkeypatch.delenv(name)


def test_defaults_match_contract() -> None:
    s = Settings()
    assert s.google_search_concurrency == 1
    assert s.google_search_min_interval_s == 2.0
    assert s.google_search_jitter_s == 0.5
    assert s.google_detail_concurrency == 3
    assert s.google_detail_jitter_ms == IntRange(min=50, max=150)
    assert (s.fast_page_size, s.fast_max_pages) == (20, 10)
    assert s.block_retry_waits_s == (30.0, 90.0)
    assert s.block_max_cells_before_stop == 3
    assert (s.breaker_google_threshold, s.breaker_site_threshold) == (2, 5)
    assert s.breaker_cooldown_max_multiplier == 16
    assert s.breaker_half_open_trials == 2
    assert (s.site_concurrency, s.site_min_interval_s) == (16, 1.0)
    assert (s.fetch_timeout_s, s.fetch_max_bytes, s.fetch_max_redirects) == (10, 2_097_152, 5)
    assert (s.crawl_pages_key, s.crawl_pages_deep, s.crawl_deep_max_depth) == (6, 20, 2)
    assert s.crawl_budget_s == CrawlBudget(key_pages=60, deep=120)
    assert (s.render_concurrency, s.render_timeout_s, s.render_max_per_site) == (2, 20, 3)
    assert s.website_cache_ttl_s == 2_592_000
    assert s.official_confidence_threshold == 0.6
    assert s.nominatim_min_interval_s == 1.0
    assert s.http_user_agent == f"LeadAtlas/{__version__}"
    assert s.bind_host == "127.0.0.1"
    assert s.cors_origins == ()
    assert s.database_url is None
    assert s.secret_key is None


def test_breaker_cooldown_defaults_cover_every_cause() -> None:
    cooldowns = Settings().breaker_cooldown_s
    assert set(cooldowns) == set(FailureCause)
    assert cooldowns[FailureCause.CAPTCHA] == 300
    assert cooldowns[FailureCause.HTTP_429] == 60
    assert cooldowns[FailureCause.TIMEOUT] == 15
    assert cooldowns[FailureCause.OTHER] == 180


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEADATLAS_SITE_CONCURRENCY", "4")
    monkeypatch.setenv("LEADATLAS_BLOCK_RETRY_WAITS_S", "[5, 10, 20]")
    monkeypatch.setenv("LEADATLAS_GOOGLE_DETAIL_JITTER_MS", '{"min": 10, "max": 20}')
    monkeypatch.setenv("LEADATLAS_CRAWL_BUDGET_S__DEEP", "200")
    monkeypatch.setenv("LEADATLAS_BREAKER_COOLDOWN_S__CAPTCHA", "600")
    monkeypatch.setenv("LEADATLAS_CORS_ORIGINS", '["http://localhost:3000"]')
    monkeypatch.setenv("LEADATLAS_DATABASE_URL", "postgresql://u:p@h/db")
    s = Settings()
    assert s.site_concurrency == 4
    assert s.block_retry_waits_s == (5.0, 10.0, 20.0)
    assert s.google_detail_jitter_ms == IntRange(min=10, max=20)
    assert s.crawl_budget_s == CrawlBudget(key_pages=60, deep=200)
    assert s.breaker_cooldown_s[FailureCause.CAPTCHA] == 600
    assert s.breaker_cooldown_s[FailureCause.HTTP_429] == 60
    assert s.cors_origins == ("http://localhost:3000",)
    assert s.require_database_url().get_secret_value() == "postgresql://u:p@h/db"
    assert "u:p" not in repr(s)


def test_cooldown_mapping_override_by_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEADATLAS_BREAKER_COOLDOWN_S", '{"http_403": 1}')
    cooldowns = Settings().breaker_cooldown_s
    assert cooldowns[FailureCause.HTTP_403] == 1
    assert len(cooldowns) == len(DEFAULT_BREAKER_COOLDOWN_S)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LEADATLAS_SITE_CONCURRENCY", "0"),
        ("LEADATLAS_FETCH_TIMEOUT_S", "-1"),
        ("LEADATLAS_BLOCK_RETRY_WAITS_S", "[-1]"),
        ("LEADATLAS_OFFICIAL_CONFIDENCE_THRESHOLD", "1.5"),
        ("LEADATLAS_GOOGLE_DETAIL_JITTER_MS", '{"min": 200, "max": 100}'),
        ("LEADATLAS_BREAKER_COOLDOWN_S__TIMEOUT", "-5"),
        ("LEADATLAS_BREAKER_COOLDOWN_S__NOT_A_CAUSE", "5"),
        ("LEADATLAS_DB_CONNECT_TIMEOUT_S", "0"),
        ("LEADATLAS_DB_CONNECT_TIMEOUT_S", "-1"),
        ("LEADATLAS_DB_CONNECT_TIMEOUT_S", "300.5"),
        ("LEADATLAS_DB_CONNECT_TIMEOUT_S", "null"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "www.google.com"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "ftp://www.google.com"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "https://www.google.com/maps"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "https://www.google.com/"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "https://www.google.com?hl=en"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "http:// with a space"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", "https://"),
        ("LEADATLAS_MAPS_GOOGLE_ORIGIN", ""),
    ],
)
def test_invalid_values_rejected(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    "value", ["http://127.0.0.1:8765", "https://maps.google.com", "https://www.google.com"]
)
def test_google_origin_accepts_any_bare_http_origin(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    """``maps_google_origin``: an ``http(s)://`` origin with no path, query or fragment."""
    monkeypatch.setenv("LEADATLAS_MAPS_GOOGLE_ORIGIN", value)
    assert Settings().maps_google_origin == value


def test_connect_timeout_range(monkeypatch: pytest.MonkeyPatch) -> None:
    """``db_connect_timeout_s``: seconds, greater than 0 and at most 300."""
    assert Settings().db_connect_timeout_s == 10.0
    monkeypatch.setenv("LEADATLAS_DB_CONNECT_TIMEOUT_S", "300")
    assert Settings().db_connect_timeout_s == 300.0
    monkeypatch.setenv("LEADATLAS_DB_CONNECT_TIMEOUT_S", "0.25")
    assert Settings().db_connect_timeout_s == 0.25


def test_cooldown_non_mapping_value_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(breaker_cooldown_s=5)  # type: ignore[arg-type]  # wrong type on purpose


def test_int_range_validation() -> None:
    assert IntRange(min=3, max=3).max == 3
    with pytest.raises(ValidationError):
        IntRange(min=-1, max=3)


def test_missing_secrets_raise_config_error() -> None:
    s = Settings()
    with pytest.raises(ConfigError, match="LEADATLAS_DATABASE_URL"):
        s.require_database_url()
    with pytest.raises(ConfigError, match="LEADATLAS_SECRET_KEY"):
        s.require_secret_key()
    with pytest.raises(ConfigError):
        Settings(secret_key=SecretStr("")).require_secret_key()
    key = SecretStr("k")
    assert Settings(secret_key=key).require_secret_key() is key


def test_settings_are_frozen() -> None:
    s = Settings()
    with pytest.raises(ValidationError):
        s.site_concurrency = 2  # type: ignore[misc]  # frozen on purpose
