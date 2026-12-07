"""Process-wide collaborators of the orchestrator: ``Deps`` and ``Gates`` (06 A4.1)."""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from leadatlas.domain import (
    BrowserLifecycle,
    BusinessRepo,
    CircuitBreaker,
    Clock,
    CollectMode,
    DetailEnricher,
    DomainVerifier,
    GeoArea,
    Geocoder,
    GeoPoint,
    GridPlanner,
    HealthRepo,
    JobRepo,
    JobSignals,
    MailCheckApplier,
    PhoneNormalizer,
    PlaceCollector,
    RateLimiter,
    Rng,
    ScoreProfileRepo,
    Scorer,
    ScoreRepo,
    Settings,
    SiteCrawler,
    WebsiteClassifier,
    WebsiteRepo,
)
from leadatlas.reliability import DriftRecorder


class DistanceFn(Protocol):
    """``coverage.distance_from_center_m``: metres from the area centre, ``None`` if unknown."""

    def __call__(self, area: GeoArea, point: GeoPoint | None, /) -> float | None:
        """Return the distance of ``point`` from the centre of ``area``."""


class InAreaFn(Protocol):
    """``coverage.is_in_area``: whether a point counts as inside the job's area."""

    def __call__(self, area: GeoArea, point: GeoPoint | None, /, *, strict_clip: bool) -> bool:
        """Return whether ``point`` is inside ``area`` (unknown points count as inside)."""


@dataclass(frozen=True, slots=True)
class Gates:
    """Process-global concurrency limits shared by every job and the canary."""

    google_search: asyncio.Semaphore
    google_detail: asyncio.Semaphore
    sites: asyncio.Semaphore

    @classmethod
    def from_settings(cls, settings: Settings) -> "Gates":
        """Semaphores sized by ``google_search_concurrency``, ``google_detail_concurrency`` and
        ``site_concurrency``."""
        return cls(
            google_search=asyncio.Semaphore(settings.google_search_concurrency),
            google_detail=asyncio.Semaphore(settings.google_detail_concurrency),
            sites=asyncio.Semaphore(settings.site_concurrency),
        )


@dataclass(frozen=True, slots=True)
class Deps:
    """Every port the pipeline uses; one instance per process, built by ``bootstrap.py``."""

    clock: Clock
    rng: Rng
    settings: Settings
    jobs: JobRepo
    businesses: BusinessRepo
    websites: WebsiteRepo
    scores: ScoreRepo
    score_profiles: ScoreProfileRepo
    health: HealthRepo
    geocoder: Geocoder
    planner: GridPlanner
    distance_from_center_m: DistanceFn
    is_in_area: InAreaFn
    collectors: Mapping[CollectMode, PlaceCollector]
    detail: DetailEnricher
    crawler: SiteCrawler
    verifier: DomainVerifier
    mail_checks: MailCheckApplier
    phones: PhoneNormalizer
    classifier: WebsiteClassifier
    scorer: Scorer
    limiter: RateLimiter
    breaker: CircuitBreaker
    signals: JobSignals
    browsers: Sequence[BrowserLifecycle]
    drift: DriftRecorder
    gates: Gates
