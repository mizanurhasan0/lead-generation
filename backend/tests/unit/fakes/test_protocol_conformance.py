"""Static proof that each fake satisfies its port: mypy checks every annotated assignment."""

from leadatlas.domain import (
    BrowserLifecycle,
    BusinessRepo,
    CircuitBreaker,
    Clock,
    DetailEnricher,
    DomainVerifier,
    ExportRepo,
    GeocodeCache,
    Geocoder,
    HealthRepo,
    JobRepo,
    JobSignals,
    MailCheckApplier,
    MaintenanceRepo,
    PageRenderer,
    PlaceCollector,
    ProxyPool,
    RateLimiter,
    Rng,
    SafeFetcher,
    ScoreProfileRepo,
    ScoreRepo,
    SiteCrawler,
    TaskQueue,
    WebsiteClassifier,
    WebsiteRepo,
)
from tests.fakes import (
    FakeBrowsers,
    FakeCircuitBreaker,
    FakeClock,
    FakeDetailEnricher,
    FakeDomainVerifier,
    FakeFetcher,
    FakeGeocoder,
    FakeMailCheckApplier,
    FakeMaintenanceRepo,
    FakeProxyPool,
    FakeRateLimiter,
    FakeRenderer,
    FakeRng,
    FakeSiteCrawler,
    FakeTaskQueue,
    FakeWebsiteClassifier,
    InMemoryBusinessRepo,
    InMemoryExportRepo,
    InMemoryGeocodeCache,
    InMemoryHealthRepo,
    InMemoryJobRepo,
    InMemoryJobSignals,
    InMemoryScoreProfileRepo,
    InMemoryScoreRepo,
    InMemoryWebsiteRepo,
    MemoryStore,
    ScriptedCollector,
)


def test_every_fake_satisfies_its_port() -> None:
    clock: Clock = FakeClock()
    rng: Rng = FakeRng(seed=1)
    limiter: RateLimiter = FakeRateLimiter()
    breaker: CircuitBreaker = FakeCircuitBreaker()
    proxies: ProxyPool = FakeProxyPool()
    queue: TaskQueue = FakeTaskQueue()
    collector: PlaceCollector = ScriptedCollector()
    enricher: DetailEnricher = FakeDetailEnricher()
    geocoder: Geocoder = FakeGeocoder()
    fetcher: SafeFetcher = FakeFetcher()
    renderer: PageRenderer = FakeRenderer()
    crawler: SiteCrawler = FakeSiteCrawler(clock)
    verifier: DomainVerifier = FakeDomainVerifier()
    classifier: WebsiteClassifier = FakeWebsiteClassifier()
    applier: MailCheckApplier = FakeMailCheckApplier()
    signals: JobSignals = InMemoryJobSignals()
    browsers: BrowserLifecycle = FakeBrowsers()
    scores: ScoreRepo = InMemoryScoreRepo()
    profiles: ScoreProfileRepo = InMemoryScoreProfileRepo()
    geocache: GeocodeCache = InMemoryGeocodeCache(clock)
    health: HealthRepo = InMemoryHealthRepo()
    exports: ExportRepo = InMemoryExportRepo(clock)
    maintenance: MaintenanceRepo = FakeMaintenanceRepo()
    store = MemoryStore()  # business, website and job rows share one in-memory database
    businesses: BusinessRepo = InMemoryBusinessRepo(clock, store)
    websites: WebsiteRepo = InMemoryWebsiteRepo(clock, store)
    jobs: JobRepo = InMemoryJobRepo(clock, store)
    ports = (
        clock, rng, limiter, breaker, proxies, queue, collector, enricher, geocoder, fetcher,
        renderer, crawler, verifier, classifier, applier, signals, browsers, scores, profiles,
        geocache, health, exports, maintenance, businesses, websites, jobs,
    )  # fmt: skip
    assert all(port is not None for port in ports)
