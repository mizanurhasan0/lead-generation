"""Shared fixture of the real-Chrome tests: headed off-screen Chrome over a fake Google Maps.

Every request of every context is fulfilled from fixture payloads by Playwright routing
(``FakeMaps``); nothing reaches the real Google. The fake is wired into each new context by the
launcher's hook, before the collector attaches to the page.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

import pytest
from playwright.async_api import BrowserContext, Route
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Request as PlaywrightRequest

from leadatlas.domain import Clock
from leadatlas.maps.browser import BrowserHandle
from leadatlas.maps.browser_collector import BrowserCollector
from leadatlas.maps.browser_manager import BrowserManager
from leadatlas.maps.browser_playwright import ContextHook, PlaywrightLauncher
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.parser import GooglePlaceParser
from leadatlas.maps.tuning import BrowserModeName, MapsTuning
from leadatlas.reliability.clock import SystemClock
from tests.fakes import FakeProxyPool, FakeRateLimiter, FakeRng
from tests.fakes.google_server import empty_body, search_body, synth_records
from tests.unit.maps.collector_support import CENTER

HOME = "https://www.google.com/maps?hl=en"

SEARCH_PAGE = """<!doctype html><html><head><title>coffee shop - Google Maps</title></head><body>
<img src="/logo.png">
<div role="feed" id="feed" style="height:500px;overflow-y:scroll">__UNLUCKY__</div>
<script>
window.APP_INITIALIZATION_STATE = [[[1, 2, 3]], null, null, {"tg": [null, null, __STATE__]}];
const feed = document.getElementById("feed");
let offset = 20, loading = false, done = false;
function addCards(n, start) {
  for (let i = 0; i < n; i++) {
    const div = document.createElement("div");
    const a = document.createElement("a");
    a.href = "/maps/place/P" + (start + i) + "/data=!1s0x1:0x" + (start + i).toString(16);
    a.textContent = "Place " + (start + i);
    a.style.display = "block"; a.style.height = "90px";
    div.appendChild(a); feed.appendChild(div);
  }
}
addCards(__FIRST__, 0);
feed.addEventListener("scroll", async () => {
  if (loading || done) return;
  if (feed.scrollTop + feed.clientHeight < feed.scrollHeight - 40) return;
  loading = true;
  const r = await fetch("/search?tbm=map&authuser=0&hl=en&q=coffee&pb=!7i20!8i" + offset);
  await r.text();
  const n = parseInt(r.headers.get("x-count"), 10);
  addCards(n, offset); offset += 20;
  if (n < 20) {
    done = true;
    const end = document.createElement("div");
    end.textContent = "You've reached the end of the list.";
    feed.appendChild(end);
  }
  loading = false;
});
</script></body></html>"""

UNLUCKY_CARD = (
    '<div><a href="/maps/place/Unusual+Traffic">Unusual Traffic Bar &amp; Grill</a></div>'
)
"""A feed card for a business with an unlucky name (decision c)."""

TITLED_BLOCK = "<html><head><title>Unusual traffic detected from your network</title></head></html>"
"""A Maps document whose title carries a block marker (decision c: titles are still read)."""


def consent_page(accept: str, reject: str) -> str:
    """A synthetic consent interstitial: an accept form first, then a reject form."""
    return f"""<!doctype html><html><head><title>Before you continue</title></head><body>
<h1>Before you continue</h1>
<form action="https://consent.google.com/save" method="POST">
  <input type="hidden" name="choice" value="accept"><button>{accept}</button></form>
<form action="https://consent.google.com/save" method="POST">
  <input type="hidden" name="choice" value="reject"><button>{reject}</button></form>
</body></html>"""


@dataclass
class FakeMaps:
    """Fulfils every request of a context from fixture payloads; records what it saw."""

    total: int = 65
    consent: bool = False
    consent_labels: tuple[str, str] = ("Accept all", "Reject all")
    limited: bool = False
    """The search state carries no review counts (the limited view of 02 §9)."""
    unlucky_name: bool = False
    titled_block: bool = False
    hold: asyncio.Event | None = None
    """While set and unset, every ``/search`` answer waits for it (a request in flight)."""
    seen: list[str] = field(default_factory=list)
    consent_posts: list[str] = field(default_factory=list)

    async def install(self, context: BrowserContext) -> None:
        await context.route("**/*", self.handle)

    async def handle(self, route: Route, request: PlaywrightRequest) -> None:
        """Answer one request; a request aborted meanwhile has nothing left to answer."""
        url = request.url
        self.seen.append(url)
        parts = urlsplit(url)
        try:
            await self._answer(route, request, parts.hostname or "", parts.path, parts.query)
        except PlaywrightError:
            return

    async def _answer(
        self, route: Route, request: PlaywrightRequest, host: str, path: str, query: str
    ) -> None:
        if host == "consent.google.com":
            self.consent_posts.append(request.post_data or "")
            self.consent = False
            # Like Google's save step, send the browser back to the Maps home page.
            back = "<script>location.replace('https://www.google.com/maps?hl=en')</script>"
            await route.fulfill(status=200, content_type="text/html", body=back)
        elif path == "/maps":
            await route.fulfill(status=200, content_type="text/html", body="<html>home</html>")
        elif path.startswith("/maps/search/"):
            body = TITLED_BLOCK if self.titled_block else self._search_page()
            await route.fulfill(status=200, content_type="text/html", body=body)
        elif path == "/search":
            await self._search(route, query)
        else:
            await route.fulfill(status=204, body="")

    async def _search(self, route: Route, query: str) -> None:
        if self.hold is not None:
            await self.hold.wait()
        offset = int(dict(parse_qsl(query))["pb"].split("!8i")[1])
        count = max(0, min(20, self.total - offset))
        records = synth_records(count, start=offset, center=CENTER, limited=self.limited)
        body = search_body(records) if count else empty_body()
        await route.fulfill(
            status=200,
            body=body,
            headers={"content-type": "application/json", "x-count": str(count)},
        )

    def _search_page(self) -> str:
        if self.consent:
            return consent_page(*self.consent_labels)
        state = search_body(synth_records(min(20, self.total), center=CENTER, limited=self.limited))
        page = SEARCH_PAGE.replace("__STATE__", json.dumps(state)).replace(
            "__FIRST__", str(min(20, self.total))
        )
        return page.replace("__UNLUCKY__", UNLUCKY_CARD if self.unlucky_name else "")


class CountingLauncher(PlaywrightLauncher):
    """Counts how often Chrome was launched (a relaunch would show)."""

    def __init__(self, *, hook: ContextHook | None = None) -> None:
        super().__init__(hook=hook)
        self.launches = 0

    async def launch(self, mode: BrowserModeName) -> BrowserHandle:
        self.launches += 1
        return await super().launch(mode)


@dataclass
class Chrome:
    """One headed off-screen Chrome over ``FakeMaps``, with the collector built on it."""

    collector: BrowserCollector
    manager: BrowserManager
    maps: FakeMaps
    launcher: CountingLauncher
    clock: Clock
    tuning: MapsTuning


@pytest.fixture
async def chrome() -> AsyncIterator[Chrome]:
    maps = FakeMaps()
    tuning = MapsTuning(scroll_settle_ms=4000, feed_wait_s=10, state_wait_s=5, nav_timeout_s=20)
    clock = SystemClock()
    deps = MapsDeps(
        parser=GooglePlaceParser(clock),
        clock=clock,
        rng=FakeRng(1),
        rate_limiter=FakeRateLimiter(),
        proxy_pool=FakeProxyPool(),
        tuning=tuning,
    )
    launcher = CountingLauncher(hook=maps.install)
    manager = BrowserManager(tuning, clock, launcher)
    try:
        yield Chrome(BrowserCollector(deps, manager), manager, maps, launcher, clock, tuning)
    finally:
        await manager.aclose()
