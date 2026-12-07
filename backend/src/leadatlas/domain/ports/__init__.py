"""Ports: the interfaces modules code against (01-contracts.md section 4).

All ports are ``typing.Protocol``. Implementations live in the module named on each port;
in-memory fakes live in ``tests/fakes``. Limiter and breaker target keys are fixed strings:
``google.search``, ``google.detail``, ``nominatim`` and ``site:<registrable domain>``.
"""

from leadatlas.domain.ports.collection import (
    DetailEnricher,
    GeocodeCache,
    Geocoder,
    GridPlanner,
    PlaceCollector,
    PlaceParser,
)
from leadatlas.domain.ports.infra import (
    SITE_TARGET_PREFIX,
    TARGET_GOOGLE_DETAIL,
    TARGET_GOOGLE_SEARCH,
    TARGET_NOMINATIM,
    BreakerDecision,
    BrowserLifecycle,
    CircuitBreaker,
    Clock,
    JobSignals,
    JsonValue,
    Proxy,
    ProxyPool,
    RateLimiter,
    Rng,
    TaskQueue,
    site_target,
)
from leadatlas.domain.ports.processing import (
    DomainVerifier,
    Exporter,
    MailCheckApplier,
    PageRenderer,
    PhoneNormalizer,
    SafeFetcher,
    Scorer,
    SiteCrawler,
    WebsiteClassifier,
)
from leadatlas.domain.ports.storage import BusinessRepo, JobRepo, UpsertResult, WebsiteRepo
from leadatlas.domain.ports.storage_ops import (
    ExportRepo,
    HealthRepo,
    MaintenanceRepo,
    ScoreProfileRepo,
    ScoreRepo,
)

__all__ = [
    "SITE_TARGET_PREFIX",
    "TARGET_GOOGLE_DETAIL",
    "TARGET_GOOGLE_SEARCH",
    "TARGET_NOMINATIM",
    "BreakerDecision",
    "BrowserLifecycle",
    "BusinessRepo",
    "CircuitBreaker",
    "Clock",
    "DetailEnricher",
    "DomainVerifier",
    "ExportRepo",
    "Exporter",
    "GeocodeCache",
    "Geocoder",
    "GridPlanner",
    "HealthRepo",
    "JobRepo",
    "JobSignals",
    "JsonValue",
    "MailCheckApplier",
    "MaintenanceRepo",
    "PageRenderer",
    "PhoneNormalizer",
    "PlaceCollector",
    "PlaceParser",
    "Proxy",
    "ProxyPool",
    "RateLimiter",
    "Rng",
    "SafeFetcher",
    "ScoreProfileRepo",
    "ScoreRepo",
    "Scorer",
    "SiteCrawler",
    "TaskQueue",
    "UpsertResult",
    "WebsiteClassifier",
    "WebsiteRepo",
    "site_target",
]
