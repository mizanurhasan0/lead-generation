"""Shared rig of the composition-root tests: settings, an injected ``MapsFactory`` and spies."""

from collections.abc import Mapping

from pydantic import SecretStr

from leadatlas.bootstrap import MapsContext, MapsPorts
from leadatlas.domain import CollectMode, Proxy, Settings
from leadatlas.maps import GooglePlaceParser
from leadatlas.maps.browser import BrowserHandle
from leadatlas.maps.transport import TransportResponse
from leadatlas.maps.tuning import BrowserModeName
from tests.fakes import (
    FakeBrowsers,
    FakeClock,
    FakeDetailEnricher,
    FakeProxyPool,
    FakeRateLimiter,
    FakeRng,
)
from tests.integration.pipeline.fakes import ScriptCollector

LEAK_SENTINEL = "SENTINEL-7f3a"
"""Stands in for the database password; no output may ever contain it."""

TEST_KEY = "bootstrap-test-key-0123456789abcdef"
UNREACHABLE_URL = f"postgresql+asyncpg://leadatlas:{LEAK_SENTINEL}@127.0.0.1:1/none"
"""Port 1 of the loopback interface refuses at once, so no test waits on a timeout."""


def settings(**overrides: object) -> Settings:
    """Settings for an unreachable database; retries are off, so nothing ever really sleeps."""
    fields: dict[str, object] = {
        "database_url": SecretStr(UNREACHABLE_URL),
        "secret_key": SecretStr(TEST_KEY),
        "db_retry_attempts": 0,
    }
    fields.update(overrides)
    return Settings.model_validate(fields)


def maps_context(cfg: Settings) -> MapsContext:
    """What ``build_container`` hands to the ``MapsFactory``."""
    clock = FakeClock()
    return MapsContext(
        cfg, clock, FakeRng(), FakeRateLimiter(clock), FakeProxyPool(), GooglePlaceParser(clock)
    )


class SpyMaps:
    """An injected ``MapsFactory`` of scripted fakes that records ``aclose`` and its context."""

    def __init__(self) -> None:
        self.closed = 0
        self.context: MapsContext | None = None

    def __call__(self, context: MapsContext) -> MapsPorts:
        collector = ScriptCollector(context.clock)
        self.context = context
        return MapsPorts(
            collectors=dict.fromkeys(CollectMode, collector),
            detail=FakeDetailEnricher(),
            browsers=(FakeBrowsers(),),
            aclose=self._aclose,
        )

    async def _aclose(self) -> None:
        self.closed += 1


class SpyLauncher:
    """A ``BrowserLauncher`` that must never be asked to launch; ``aclose`` appends to ``log``."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.log: list[str] = [] if log is None else log
        self.launches = 0
        self.closed = 0

    async def launch(self, mode: BrowserModeName) -> BrowserHandle:
        self.launches += 1
        msg = f"construction must not launch Chrome (mode {mode})"
        raise AssertionError(msg)

    async def aclose(self) -> None:
        self.closed += 1
        self.log.append("launcher")


class SpyTransport:
    """A ``GoogleTransport`` that must never send; ``aclose`` appends to ``log``."""

    def __init__(self, log: list[str] | None = None, *, fails: bool = False) -> None:
        self.log: list[str] = [] if log is None else log
        self.fails = fails
        self.requests = 0
        self.closed = 0

    async def get(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        timeout_s: float,
        proxy: Proxy | None = None,
    ) -> TransportResponse:
        del params, timeout_s, proxy  # the signature is the point; a spy sends nothing
        self.requests += 1
        msg = f"construction must not request {url}"
        raise AssertionError(msg)

    async def aclose(self) -> None:
        self.closed += 1
        self.log.append("transport")
        if self.fails:
            msg = "transport refused to close"
            raise RuntimeError(msg)


def refuse(*_args: object, **_kwargs: object) -> None:
    """Stand-in for a side effect a test forbids."""
    msg = "forbidden side effect during construction"
    raise AssertionError(msg)
