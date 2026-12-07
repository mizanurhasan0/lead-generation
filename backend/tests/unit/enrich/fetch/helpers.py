"""Test doubles for the fetch layer: scripted resolver, mock HTTP routes and a fetcher factory."""

from collections import deque
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx

from leadatlas.domain import Settings
from leadatlas.enrich.fetch.fetcher import HttpSafeFetcher
from tests.fakes import FakeCircuitBreaker, FakeClock, FakeProxyPool, FakeRateLimiter

PUBLIC_IP = "93.184.216.34"
PUBLIC_IP_2 = "93.184.216.35"
FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "sites"


def fixture_text(name: str) -> str:
    """Return a site fixture as text."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_bytes(name: str) -> bytes:
    """Return a site fixture as bytes."""
    return (FIXTURES / name).read_bytes()


class FakeResolver:
    """Answers per host; a host with a list of answers returns them one call at a time."""

    def __init__(
        self,
        answers: Mapping[str, tuple[str, ...] | list[tuple[str, ...]]],
        *,
        timeouts: set[str] | None = None,
        failures: set[str] | None = None,
        default: tuple[str, ...] = (),
    ) -> None:
        self._answers: dict[str, deque[tuple[str, ...]] | tuple[str, ...]] = {
            host: deque(value) if isinstance(value, list) else value
            for host, value in answers.items()
        }
        self._timeouts = timeouts or set()
        self._failures = failures or set()
        self._default = default
        self.calls: list[str] = []

    async def resolve(self, host: str) -> tuple[str, ...]:
        """Return the scripted answer for ``host``."""
        self.calls.append(host)
        if host in self._timeouts:
            raise TimeoutError
        if host in self._failures:
            msg = "resolver failure"
            raise OSError(msg)
        answer = self._answers.get(host, self._default)
        if isinstance(answer, deque):
            return answer.popleft() if len(answer) > 1 else answer[0]
        return answer


Handler = Callable[[httpx.Request], httpx.Response]


def html_response(body: str | bytes, status: int = 200, **headers: str) -> httpx.Response:
    """Return an HTML response with the given body."""
    content = body.encode() if isinstance(body, str) else body
    merged = {"content-type": "text/html; charset=utf-8"} | {
        k.replace("_", "-"): v for k, v in headers.items()
    }
    return httpx.Response(status, headers=merged, content=content)


class Harness:
    """A fetcher wired to fakes, recording every request sent to the mock transport."""

    def __init__(
        self,
        handler: Handler,
        *,
        resolver: FakeResolver | None = None,
        settings: Settings | None = None,
        proxies: FakeProxyPool | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.requests: list[httpx.Request] = []
        self.clock = FakeClock()
        self.limiter = FakeRateLimiter()
        self.breaker = FakeCircuitBreaker()
        self.resolver = resolver or FakeResolver({}, default=(PUBLIC_IP,))

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        self.fetcher = HttpSafeFetcher(
            settings or Settings(),
            self.limiter,
            self.breaker,
            self.clock,
            proxies,
            resolver=self.resolver,
            transport=transport or httpx.MockTransport(record),
        )

    def records(self) -> int:
        """Return how many breaker records were made."""
        return len(self.breaker.successes) + len(self.breaker.failures)
