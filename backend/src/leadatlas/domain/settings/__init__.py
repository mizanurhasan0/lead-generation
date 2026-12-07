"""Tunable settings (01-contracts.md section 7), read from ``LEADATLAS_*`` environment variables.

A ``.env`` file in the working directory supplies the same names at a lower priority: a real
environment variable always overrides the file.

One ``Settings`` class assembled from one group per module. Nested values can be given as JSON
(``LEADATLAS_GOOGLE_DETAIL_JITTER_MS='{"min":10,"max":20}'``) or per key with ``__``
(``LEADATLAS_BREAKER_COOLDOWN_S__CAPTCHA=600``). The value ``null`` sets an optional setting to
``None``.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict

from leadatlas.domain.settings.core import DEFAULT_BREAKER_COOLDOWN_S, CoreSettings
from leadatlas.domain.settings.coverage import CoverageSettings
from leadatlas.domain.settings.enrich import EnrichSettings
from leadatlas.domain.settings.export import ExportSettings
from leadatlas.domain.settings.hosts import DNS_PORT, HostPort, parse_host_port
from leadatlas.domain.settings.jobs import JobsSettings
from leadatlas.domain.settings.maps import MapsSettings
from leadatlas.domain.settings.storage import StorageSettings
from leadatlas.domain.settings.types import (
    CanaryFill,
    CrawlBudget,
    EnrichSeconds,
    FloatRange,
    IntRange,
    TokenBucketSpec,
)

__all__ = [
    "DEFAULT_BREAKER_COOLDOWN_S",
    "DNS_PORT",
    "CanaryFill",
    "CrawlBudget",
    "EnrichSeconds",
    "FloatRange",
    "HostPort",
    "IntRange",
    "Settings",
    "TokenBucketSpec",
    "parse_host_port",
]


class Settings(
    BaseSettings,
    CoreSettings,
    MapsSettings,
    CoverageSettings,
    EnrichSettings,
    StorageSettings,
    JobsSettings,
    ExportSettings,
):
    """All tunables of every module; frozen, unknown keys rejected."""

    model_config = SettingsConfigDict(
        env_prefix="LEADATLAS_",
        env_nested_delimiter="__",
        env_parse_none_str="null",
        env_file=".env",
        frozen=True,
        extra="forbid",
    )
