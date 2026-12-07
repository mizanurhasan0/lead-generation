"""In-memory implementations of the domain ports, shared by the tests of every module.

Every fake is deterministic and records its calls for assertions. ``factories`` builds
valid domain objects with overridable fields.
"""

from tests.fakes.clock import DEFAULT_START, FakeClock, FakeRng
from tests.fakes.coverage import FakeGeocoder
from tests.fakes.enrich import (
    UNSCRIPTED_DOMAIN,
    CrawlCall,
    FakeDomainVerifier,
    FakeFetcher,
    FakeRenderer,
    FakeSiteCrawler,
    FetchCall,
    RenderCall,
    dns_error,
)
from tests.fakes.maps import EMPTY_COLLECT_RESULT, FakeDetailEnricher, ScriptedCollector
from tests.fakes.ops import (
    FakeBrowsers,
    FakeMailCheckApplier,
    FakeWebsiteClassifier,
    InMemoryJobSignals,
)
from tests.fakes.queue import FakeTaskQueue, QueuedTask
from tests.fakes.reliability import ALLOW, FakeCircuitBreaker, FakeProxyPool, FakeRateLimiter
from tests.fakes.repos import (
    FakeMaintenanceRepo,
    InMemoryBusinessRepo,
    InMemoryExportRepo,
    InMemoryGeocodeCache,
    InMemoryHealthRepo,
    InMemoryJobRepo,
    InMemoryScoreProfileRepo,
    InMemoryScoreRepo,
    InMemoryWebsiteRepo,
    MemoryStore,
    PurgeCall,
    in_memory_repositories,
)

__all__ = [
    "ALLOW",
    "DEFAULT_START",
    "EMPTY_COLLECT_RESULT",
    "UNSCRIPTED_DOMAIN",
    "CrawlCall",
    "FakeBrowsers",
    "FakeCircuitBreaker",
    "FakeClock",
    "FakeDetailEnricher",
    "FakeDomainVerifier",
    "FakeFetcher",
    "FakeGeocoder",
    "FakeMailCheckApplier",
    "FakeMaintenanceRepo",
    "FakeProxyPool",
    "FakeRateLimiter",
    "FakeRenderer",
    "FakeRng",
    "FakeSiteCrawler",
    "FakeTaskQueue",
    "FakeWebsiteClassifier",
    "FetchCall",
    "InMemoryBusinessRepo",
    "InMemoryExportRepo",
    "InMemoryGeocodeCache",
    "InMemoryHealthRepo",
    "InMemoryJobRepo",
    "InMemoryJobSignals",
    "InMemoryScoreProfileRepo",
    "InMemoryScoreRepo",
    "InMemoryWebsiteRepo",
    "MemoryStore",
    "PurgeCall",
    "QueuedTask",
    "RenderCall",
    "ScriptedCollector",
    "dns_error",
    "in_memory_repositories",
]
