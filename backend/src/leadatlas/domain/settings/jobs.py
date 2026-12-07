"""Jobs and reliability settings (01-contracts.md section 7.6, 06-jobs-reliability.md C6)."""

from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, PositiveFloat, PositiveInt, SecretStr, model_validator

from leadatlas.domain.base import FREEZE_MAPPING, MAPPING_AS_DICT
from leadatlas.domain.models import GeoPoint
from leadatlas.domain.settings.types import CanaryFill, Fraction, TokenBucketSpec

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
RateBuckets = Annotated[Mapping[str, TokenBucketSpec], FREEZE_MAPPING, MAPPING_AS_DICT]
"""Rate-limit target class (``google.search``, ``site``, …) mapped to an optional bucket."""

MIN_MAP_ZOOM = 1
MAX_MAP_ZOOM = 21
HEARTBEATS_PER_VISIBILITY_TIMEOUT = 4
"""A lease must outlast this many missed heartbeats (06 C6: 120 s and 30 s), so the worker
notices a lost lease at half the lease and stops its handler before another worker takes it."""


class JobsSettings(BaseModel):
    """Tunables of the ``jobs`` and ``reliability`` modules."""

    job_concurrency: PositiveInt = 1
    aux_task_concurrency: PositiveInt = 2
    queue_poll_interval_s: PositiveFloat = 1.0
    queue_visibility_timeout_s: PositiveFloat = 120.0
    queue_heartbeat_interval_s: PositiveFloat = 30.0
    queue_single_worker: bool = True
    queue_done_retention_s: PositiveInt = 604_800
    shutdown_grace_s: PositiveFloat = 25.0
    progress_min_interval_s: PositiveFloat = 1.0
    cancel_poll_interval_s: PositiveFloat = 1.0
    stop_grace_s: PositiveFloat = 30.0
    block_max_wait_s: PositiveFloat = 600.0
    error_budget_consecutive: PositiveInt = 3
    error_budget_total: PositiveInt = 10
    detail_recheck_ttl_s: int = Field(default=2_592_000, ge=0)
    sse_poll_interval_s: PositiveFloat = 2.0
    sse_heartbeat_s: PositiveFloat = 15.0
    breaker_trial_timeout_s: PositiveFloat = 120.0
    breaker_half_open_retry_s: PositiveFloat = 5.0
    breaker_entry_ttl_s: PositiveFloat = 3_600.0
    rate_buckets: RateBuckets = Field(default_factory=dict, validate_default=True)
    proxies: tuple[SecretStr, ...] = ()
    proxy_fail_threshold: PositiveInt = 3
    proxy_quarantine_s: PositiveFloat = 300.0
    canary_enabled: bool = True
    canary_keyword: str = Field(default="cafe", min_length=2, max_length=120)
    canary_center: GeoPoint = GeoPoint(lat=40.7580, lng=-73.9855)
    canary_zoom: int = Field(default=15, ge=MIN_MAP_ZOOM, le=MAX_MAP_ZOOM)
    canary_fast_interval_s: PositiveFloat = 21_600.0
    canary_browser_interval_s: PositiveFloat = 86_400.0
    canary_confirm_delay_s: PositiveFloat = 900.0
    canary_min_places: PositiveInt = 10
    canary_min_fill: CanaryFill = CanaryFill()
    canary_max_fallback_ratio: Fraction = 0.20
    drift_trip_min_places: PositiveInt = 40
    drift_trip_min_fill: Fraction = 0.5
    log_level: LogLevel = "INFO"

    @model_validator(mode="after")
    def _heartbeat_fits_lease(self) -> Self:
        interval = self.queue_heartbeat_interval_s
        visibility = self.queue_visibility_timeout_s
        if interval * HEARTBEATS_PER_VISIBILITY_TIMEOUT > visibility:
            msg = (
                "queue_heartbeat_interval_s must be at most a quarter of "
                "queue_visibility_timeout_s, so that four missed heartbeats do not outlast the "
                f"lease (got queue_heartbeat_interval_s={interval} and "
                f"queue_visibility_timeout_s={visibility})"
            )
            raise ValueError(msg)
        return self
