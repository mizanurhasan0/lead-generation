"""Per-target pacing rules for the rate limiter (06-jobs-reliability.md B2)."""

from collections.abc import Mapping
from dataclasses import dataclass

from leadatlas.domain import (
    SITE_TARGET_PREFIX,
    TARGET_GOOGLE_DETAIL,
    TARGET_GOOGLE_SEARCH,
    TARGET_NOMINATIM,
    ConfigError,
    InvalidInput,
    Settings,
    TokenBucketSpec,
)

SITE_CLASS = "site"
"""Name of the ``site:<domain>`` target class in ``rate_buckets``."""

NOMINATIM_PROCESS_SHARE = 2
"""Worker and API both call Nominatim, so each paces at twice the policy interval (06 B2)."""

NOMINATIM_JITTER_S = (0.0, 0.1)
"""Nominatim jitter is never negative, so the gap never drops below the usage policy (06 B2)."""

SITE_JITTER_S = (0.0, 0.3)
"""Jitter added to ``site_min_interval_s`` between requests to one website (06 B2)."""

MS_PER_S = 1000.0

KNOWN_CLASSES = frozenset(
    {TARGET_GOOGLE_SEARCH, TARGET_GOOGLE_DETAIL, TARGET_NOMINATIM, SITE_CLASS}
)


@dataclass(frozen=True, slots=True)
class TargetLimit:
    """Pacing of one target.

    The gap after each grant is ``min_interval_s`` plus a jitter drawn from
    ``jitter_low_s..jitter_high_s``, floored at 0. An optional token bucket also caps bursts.
    """

    min_interval_s: float
    jitter_low_s: float = 0.0
    jitter_high_s: float = 0.0
    bucket_capacity: int | None = None
    bucket_refill_per_s: float | None = None

    def __post_init__(self) -> None:
        if self.min_interval_s < 0:
            msg = f"min_interval_s must not be negative ({self.min_interval_s})"
            raise InvalidInput(msg)
        if self.jitter_low_s > self.jitter_high_s:
            msg = f"jitter range {self.jitter_low_s}..{self.jitter_high_s} is reversed"
            raise InvalidInput(msg)
        if (self.bucket_capacity is None) != (self.bucket_refill_per_s is None):
            msg = "a token bucket needs both a capacity and a refill rate"
            raise InvalidInput(msg)


@dataclass(frozen=True, slots=True)
class LimitTable:
    """Target key to limit lookup: exact keys first, then the ``site:`` prefix class."""

    exact: Mapping[str, TargetLimit]
    site: TargetLimit

    def lookup(self, target: str) -> TargetLimit:
        """Return the limit of ``target``; an unknown target raises ``InvalidInput``."""
        limit = self.exact.get(target)
        if limit is not None:
            return limit
        if self.is_site(target):
            return self.site
        msg = f"unknown rate-limit target {target!r}"
        raise InvalidInput(msg)

    def is_site(self, target: str) -> bool:
        """Whether ``target`` is a ``site:<domain>`` key (its state may be evicted)."""
        return (
            target not in self.exact
            and target.startswith(SITE_TARGET_PREFIX)
            and len(target) > len(SITE_TARGET_PREFIX)
        )


def limits_from_settings(settings: Settings) -> LimitTable:
    """Build the limit table of 06 B2 from settings.

    An unknown ``rate_buckets`` key raises ``ConfigError``, because a bucket nobody reads
    would be dead configuration.
    """
    unknown = sorted(set(settings.rate_buckets) - KNOWN_CLASSES)
    if unknown:
        msg = f"rate_buckets has unknown target classes {unknown}; use {sorted(KNOWN_CLASSES)}"
        raise ConfigError(msg)
    buckets = settings.rate_buckets
    jitter = settings.google_search_jitter_s
    detail = settings.google_detail_jitter_ms
    exact = {
        TARGET_GOOGLE_SEARCH: _limit(
            settings.google_search_min_interval_s,
            (-jitter, jitter),
            buckets.get(TARGET_GOOGLE_SEARCH),
        ),
        TARGET_GOOGLE_DETAIL: _limit(
            0.0,
            (detail.min / MS_PER_S, detail.max / MS_PER_S),
            buckets.get(TARGET_GOOGLE_DETAIL),
        ),
        TARGET_NOMINATIM: _limit(
            settings.nominatim_min_interval_s * NOMINATIM_PROCESS_SHARE,
            NOMINATIM_JITTER_S,
            buckets.get(TARGET_NOMINATIM),
        ),
    }
    site = _limit(settings.site_min_interval_s, SITE_JITTER_S, buckets.get(SITE_CLASS))
    return LimitTable(exact=exact, site=site)


def _limit(
    min_interval_s: float, jitter: tuple[float, float], bucket: TokenBucketSpec | None
) -> TargetLimit:
    return TargetLimit(
        min_interval_s=min_interval_s,
        jitter_low_s=jitter[0],
        jitter_high_s=jitter[1],
        bucket_capacity=None if bucket is None else bucket.capacity,
        bucket_refill_per_s=None if bucket is None else bucket.refill_per_s,
    )
