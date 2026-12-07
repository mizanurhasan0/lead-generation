"""Core settings: Google pacing, circuit breaker, websites, crawl budgets, deployment (01 §7.1)."""

from collections.abc import Mapping
from typing import Annotated

from pydantic import (
    BaseModel,
    Field,
    NonNegativeFloat,
    PositiveInt,
    SecretStr,
    field_validator,
)

from leadatlas import __version__
from leadatlas.domain.base import FREEZE_MAPPING, MAPPING_AS_DICT, FrozenMap
from leadatlas.domain.enums import FailureCause
from leadatlas.domain.errors import ConfigError
from leadatlas.domain.settings.types import CrawlBudget, IntRange

DEFAULT_BREAKER_COOLDOWN_S: Mapping[FailureCause, float] = FrozenMap(
    {
        FailureCause.CAPTCHA: 300.0,
        FailureCause.UNUSUAL_TRAFFIC: 300.0,
        FailureCause.HTTP_403: 120.0,
        FailureCause.HTTP_429: 60.0,
        FailureCause.HTTP_5XX: 30.0,
        FailureCause.BOT_WALL: 300.0,
        FailureCause.TIMEOUT: 15.0,
        FailureCause.CONNECTION: 20.0,
        FailureCause.EMPTY_HTML: 30.0,
        FailureCause.OTHER: 180.0,
    }
)
"""Base cooldown per failure cause, in seconds (01-contracts.md section 7)."""

CooldownMap = Annotated[Mapping[FailureCause, NonNegativeFloat], FREEZE_MAPPING, MAPPING_AS_DICT]


class CoreSettings(BaseModel):
    """Core tunables (01-contracts.md section 7.1); every number is non-negative."""

    google_search_concurrency: PositiveInt = 1
    google_search_min_interval_s: NonNegativeFloat = 2.0
    google_search_jitter_s: NonNegativeFloat = 0.5
    google_detail_concurrency: PositiveInt = 3
    google_detail_jitter_ms: IntRange = IntRange(min=50, max=150)
    fast_page_size: PositiveInt = 20
    fast_max_pages: PositiveInt = 10
    block_retry_waits_s: tuple[NonNegativeFloat, ...] = (30.0, 90.0)
    block_max_cells_before_stop: PositiveInt = 3
    breaker_google_threshold: PositiveInt = 2
    breaker_site_threshold: PositiveInt = 5
    breaker_cooldown_s: CooldownMap = DEFAULT_BREAKER_COOLDOWN_S
    breaker_cooldown_max_multiplier: PositiveInt = 16
    breaker_half_open_trials: PositiveInt = 2
    site_concurrency: PositiveInt = 16
    site_min_interval_s: NonNegativeFloat = 1.0
    fetch_timeout_s: NonNegativeFloat = 10.0
    fetch_max_bytes: PositiveInt = 2_097_152
    fetch_max_redirects: int = Field(default=5, ge=0)
    crawl_pages_key: PositiveInt = 6
    crawl_pages_deep: PositiveInt = 20
    crawl_deep_max_depth: PositiveInt = 2
    crawl_budget_s: CrawlBudget = CrawlBudget()
    render_concurrency: PositiveInt = 2
    render_timeout_s: NonNegativeFloat = 20.0
    render_max_per_site: int = Field(default=3, ge=0)
    website_cache_ttl_s: int = Field(default=2_592_000, ge=0)
    official_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    nominatim_min_interval_s: NonNegativeFloat = 1.0
    http_user_agent: str = Field(default=f"LeadAtlas/{__version__}", min_length=1)
    database_url: SecretStr | None = None
    secret_key: SecretStr | None = None
    bind_host: str = "127.0.0.1"
    cors_origins: tuple[str, ...] = ()

    @field_validator("breaker_cooldown_s", mode="before")
    @classmethod
    def _merge_cooldown_defaults(cls, value: object) -> object:
        # A partial override (one env var per cause) keeps the defaults of the other causes.
        if isinstance(value, Mapping):
            merged: dict[str, object] = {str(k): v for k, v in DEFAULT_BREAKER_COOLDOWN_S.items()}
            merged.update({str(k).lower(): v for k, v in value.items()})
            return merged
        return value

    def require_database_url(self) -> SecretStr:
        """Return ``database_url``; raise ``ConfigError`` when it is not configured."""
        return _require(self.database_url, "LEADATLAS_DATABASE_URL")

    def require_secret_key(self) -> SecretStr:
        """Return ``secret_key``; raise ``ConfigError`` when it is not configured."""
        return _require(self.secret_key, "LEADATLAS_SECRET_KEY")


def _require(value: SecretStr | None, env_name: str) -> SecretStr:
    if value is None or not value.get_secret_value():
        msg = f"{env_name} is not set; add it to the environment or .env (see .env.example)"
        raise ConfigError(msg)
    return value
