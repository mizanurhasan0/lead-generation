"""``MapsDeps``: the injected collaborators every collector and the detail enricher share."""

from dataclasses import dataclass

from leadatlas.domain import Clock, PlaceParser, ProxyPool, RateLimiter, Rng
from leadatlas.maps.tuning import MapsTuning


@dataclass(frozen=True, slots=True)
class MapsDeps:
    """Parser, time, randomness, pacing, proxies and tuning, assembled once in ``bootstrap``."""

    parser: PlaceParser
    clock: Clock
    rng: Rng
    rate_limiter: RateLimiter
    proxy_pool: ProxyPool
    tuning: MapsTuning
