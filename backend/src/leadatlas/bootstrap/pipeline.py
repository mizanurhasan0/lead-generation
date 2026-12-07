"""The construction of one process container and of the pipeline over it (06 A9).

Imported only by ``leadatlas.bootstrap``: ``base_container`` is what every role gets, and
``wire_pipeline`` adds the maps collectors and the website side for the ``worker`` and ``cli``
roles. Nothing here connects or launches anything; every client starts on first use.
"""

from dataclasses import dataclass

import httpx

from leadatlas.coverage import (
    CoverageSettings,
    NominatimGeocoder,
    QuadGridPlanner,
    distance_from_center_m,
    is_in_area,
)
from leadatlas.domain import Clock, RateLimiter, Rng, Settings
from leadatlas.enrich import (
    DefaultMailCheckApplier,
    DefaultSiteCrawler,
    DefaultWebsiteClassifier,
    DnsDomainVerifier,
    HttpSafeFetcher,
    LibPhoneNormalizer,
    PlaywrightPageRenderer,
)
from leadatlas.jobs import (
    Deps,
    ExtractorPageAnalyzer,
    Gates,
    JobRunner,
    JobService,
    PgJobSignals,
    PgTaskQueue,
    RebuildableProxyPool,
    TaskRegistry,
)
from leadatlas.jobs.container import (
    Closer,
    Container,
    MapsContext,
    MapsFactory,
    MapsPorts,
    Role,
    db_ping,
    listener_factory,
)
from leadatlas.maps.parser import GooglePlaceParser
from leadatlas.maps.parser_types import ParserLimits
from leadatlas.reliability import (
    BreakerPolicy,
    DriftRecorder,
    HealthService,
    LocalRateLimiter,
    PersistentCircuitBreaker,
    RoundRobinProxyPool,
    SystemClock,
    SystemRng,
    TripWire,
    new_uuid,
)
from leadatlas.scoring import WeightedScorer
from leadatlas.storage import build_repositories, create_database


@dataclass(frozen=True, slots=True)
class Shared:
    """Built once per container and used by the pipeline and by the task registrations."""

    rng: Rng
    limiter: RateLimiter
    breaker: PersistentCircuitBreaker
    proxies: RebuildableProxyPool
    geocoder: NominatimGeocoder
    planner: QuadGridPlanner
    signals: PgJobSignals


@dataclass(frozen=True, slots=True)
class Enrichment:
    """The website side of the pipeline: fetching, rendering, crawling and its rules."""

    renderer: PlaywrightPageRenderer
    phones: LibPhoneNormalizer
    verifier: DnsDomainVerifier
    mail_checks: DefaultMailCheckApplier
    classifier: DefaultWebsiteClassifier
    crawler: DefaultSiteCrawler


def base_container(settings: Settings, role: Role) -> tuple[Container, Shared]:
    """What every role gets: time, the database, the queue, the gates and the job service."""
    clock, rng = SystemClock(), SystemRng()
    db = create_database(settings, clock, rng)
    repos = build_repositories(db, settings, clock, rng)
    registry = TaskRegistry()
    queue = PgTaskQueue(
        db,
        clock,
        visibility_timeout_s=settings.queue_visibility_timeout_s,
        max_attempts=registry.attempts_for,
    )
    queue.dead_letter = registry.on_dead
    signals = PgJobSignals(db, clock, listener_factory(settings))
    limiter = LocalRateLimiter.from_settings(settings, clock, rng)
    breaker = PersistentCircuitBreaker(repos.health, clock, BreakerPolicy.from_settings(settings))
    proxies = RebuildableProxyPool(lambda: RoundRobinProxyPool.from_settings(settings, clock))
    coverage = CoverageSettings.from_settings(settings)
    http = httpx.AsyncClient()
    geocoder = NominatimGeocoder(
        http=http, limiter=limiter, clock=clock, cache=repos.geocode_cache, settings=coverage
    )
    planner = QuadGridPlanner(coverage, has_proxies=lambda: bool(settings.proxies))
    started = clock.now()
    container = Container(
        settings=settings,
        role=role,
        clock=clock,
        db=db,
        repos=repos,
        queue=queue,
        signals=signals,
        registry=registry,
        job_service=JobService(repos.jobs, queue, signals, geocoder, planner),
        health_service=HealthService(
            health=repos.health,
            queue=queue,
            clock=clock,
            settings=settings,
            db_ping=db_ping(db),
            worker_started_at=started if role == "worker" else None,
        ),
        geocoder=geocoder,
        started_at=started,
        proxies=proxies,
        closers=[db.dispose, signals.aclose, http.aclose],
    )
    return container, Shared(rng, limiter, breaker, proxies, geocoder, planner, signals)


def wire_pipeline(
    container: Container, shared: Shared, maps: MapsFactory
) -> tuple[Deps, JobRunner]:
    """Build the pipeline of the ``worker`` and ``cli`` roles and attach it to the container."""
    settings, clock = container.settings, container.clock
    ports = maps(
        MapsContext(
            settings, clock, shared.rng, shared.limiter, shared.proxies, _parser(clock, settings)
        )
    )
    if ports.aclose is not None:
        container.closers.append(ports.aclose)
    enrich = enrichment(settings, clock, shared, container.closers)
    deps = pipeline_deps(container, shared, ports, enrich)
    runner = JobRunner(deps)
    container.deps, container.runner = deps, runner
    return deps, runner


def _parser(clock: Clock, settings: Settings) -> GooglePlaceParser:
    return GooglePlaceParser(
        clock, limits=ParserLimits(max_payload_chars=settings.maps_max_payload_chars)
    )


def enrichment(
    settings: Settings, clock: Clock, shared: Shared, closers: list[Closer]
) -> Enrichment:
    """The crawler and the rules it shares with the enrich stage; the clients join ``closers``."""
    fetcher = HttpSafeFetcher(settings, shared.limiter, shared.breaker, clock, shared.proxies)
    renderer = PlaywrightPageRenderer(
        settings, shared.limiter, shared.breaker, clock, shared.proxies
    )
    closers.extend([fetcher.aclose, renderer.aclose])
    analyzer = ExtractorPageAnalyzer(
        max_per_kind=settings.contacts_max_per_kind,
        max_per_platform=settings.socials_max_per_platform,
        official_threshold=settings.official_confidence_threshold,
    )
    phones = LibPhoneNormalizer()
    return Enrichment(
        renderer=renderer,
        phones=phones,
        verifier=DnsDomainVerifier(settings, clock),
        mail_checks=DefaultMailCheckApplier(settings.official_confidence_threshold),
        classifier=DefaultWebsiteClassifier(frozenset(settings.fetch_allowed_ports)),
        crawler=DefaultSiteCrawler(settings, fetcher, renderer, phones, clock, analyzer=analyzer),
    )


def pipeline_deps(
    container: Container, shared: Shared, ports: MapsPorts, enrich: Enrichment
) -> Deps:
    """``Deps`` over the repositories, the maps collectors and the website side."""
    settings, clock, repos = container.settings, container.clock, container.repos
    return Deps(
        clock=clock,
        rng=shared.rng,
        settings=settings,
        jobs=repos.jobs,
        businesses=repos.businesses,
        websites=repos.websites,
        scores=repos.scores,
        score_profiles=repos.score_profiles,
        health=repos.health,
        geocoder=shared.geocoder,
        planner=shared.planner,
        distance_from_center_m=distance_from_center_m,
        is_in_area=is_in_area,
        collectors=ports.collectors,
        detail=ports.detail,
        crawler=enrich.crawler,
        verifier=enrich.verifier,
        mail_checks=enrich.mail_checks,
        phones=enrich.phones,
        classifier=enrich.classifier,
        scorer=WeightedScorer(),
        limiter=shared.limiter,
        breaker=shared.breaker,
        signals=shared.signals,
        browsers=(*ports.browsers, enrich.renderer),
        drift=DriftRecorder(repos.health, clock, TripWire.from_settings(settings), new_uuid),
        gates=Gates.from_settings(settings),
    )
