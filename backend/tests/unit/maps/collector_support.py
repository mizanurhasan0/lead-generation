"""Shared fakes for the collector tests: scripted transport, scripted Maps page and browser."""

import asyncio
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Self

from leadatlas.domain import BBox, Cell, CellId, CellQuery, GeoPoint, Proxy
from leadatlas.maps.browser import (
    BrowserHandle,
    ContextHandle,
    ContextOptions,
    MapsPage,
    MapsRequest,
    MapsResponse,
    NavigationFailedError,
    NavigationTimeoutError,
    PageClosedError,
)
from leadatlas.maps.browser_manager import BrowserManager
from leadatlas.maps.browser_playwright import EVALUATE_TIMEOUT_S
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.page_scripts import (
    CONSENT_CLICK,
    CONSENT_PROBE,
    FEED_METRICS,
    IN_PAGE_ABORT,
    IN_PAGE_FETCH,
    LINK_HARVEST,
    READ_USER_AGENT,
    STATE_READER,
)
from leadatlas.maps.parser import GooglePlaceParser
from leadatlas.maps.transport import TransportResponse
from leadatlas.maps.tuning import MapsTuning
from tests.fakes import FakeClock, FakeProxyPool, FakeRateLimiter, FakeRng
from tests.fakes.google_server import empty_body, search_body, synth_records

CENTER = GeoPoint(lat=30.2672, lng=-97.7431)
CHROME_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)


def make_cell(center: GeoPoint = CENTER, half: float = 0.05, zoom: int = 14) -> Cell:
    """A cell around ``center``."""
    bbox = BBox(
        min_lat=center.lat - half,
        min_lng=center.lng - half,
        max_lat=center.lat + half,
        max_lng=center.lng + half,
    )
    return Cell(id=CellId("c-1"), bbox=bbox, center=center, zoom=zoom, depth=0)


def make_query(**overrides: object) -> CellQuery:
    """A coffee-shop query over ``make_cell()``."""
    values: dict[str, object] = {"keyword": "coffee shop", "cell": make_cell()}
    values.update(overrides)
    return CellQuery.model_validate(values)


@dataclass
class Rig:
    """The injected collaborators of one test, kept for assertions."""

    clock: FakeClock
    limiter: FakeRateLimiter
    proxies: FakeProxyPool
    rng: FakeRng
    deps: MapsDeps


def make_rig(
    tuning: MapsTuning | None = None, proxies: Sequence[Proxy] = (), rng: FakeRng | None = None
) -> Rig:
    """Deps with fakes; the rng is seeded unless one is given."""
    clock = FakeClock()
    limiter = FakeRateLimiter()
    pool = FakeProxyPool(proxies)
    rng = rng or FakeRng(7)
    deps = MapsDeps(
        parser=GooglePlaceParser(clock),
        clock=clock,
        rng=rng,
        rate_limiter=limiter,
        proxy_pool=pool,
        tuning=tuning or MapsTuning(),
    )
    return Rig(clock, limiter, pool, rng, deps)


def page_reply(
    count: int, *, start: int = 0, center: GeoPoint | None = CENTER
) -> TransportResponse:
    """A 200 fast-search answer with ``count`` synthetic records (``0`` = genuinely empty)."""
    body = search_body(synth_records(count, start=start, center=center)) if count else empty_body()
    return TransportResponse(200, "https://www.google.com/search", "application/json", body)


def http_reply(status: int, body: str = "", *, location: str | None = None) -> TransportResponse:
    """Any other answer."""
    return TransportResponse(status, "https://www.google.com/search", "text/html", body, location)


type Scripted = TransportResponse | BaseException | Callable[[Mapping[str, str]], TransportResponse]
"""A queued answer: returned as is (an exception is raised), or built from the params."""


@dataclass
class ScriptedTransport:
    """Returns scripted answers in order; then ``default`` (a callable of the params)."""

    script: deque[Scripted] = field(default_factory=deque)
    default: Callable[[Mapping[str, str]], TransportResponse] | None = None
    calls: list[tuple[str, dict[str, str], Proxy | None]] = field(default_factory=list)

    def add(self, *items: Scripted) -> Self:
        """Queue answers."""
        self.script.extend(items)
        return self

    async def get(
        self, url: str, params: Mapping[str, str], *, timeout_s: float, proxy: Proxy | None = None
    ) -> TransportResponse:
        """Pop the next scripted answer."""
        assert timeout_s > 0
        self.calls.append((url, dict(params), proxy))
        item: Scripted | None = self.script.popleft() if self.script else self.default
        if item is None:
            msg = "ScriptedTransport ran out of answers"
            raise AssertionError(msg)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, TransportResponse):
            return item
        return item(params)


def paged(
    total: int, *, center: GeoPoint | None = CENTER
) -> Callable[[Mapping[str, str]], TransportResponse]:
    """A default answer serving ``total`` results by the pb offset."""
    import re  # noqa: PLC0415

    def answer(params: Mapping[str, str]) -> TransportResponse:
        match = re.search(r"!8i(\d+)", params["pb"])
        offset = 0 if match is None else int(match.group(1))
        return page_reply(max(0, min(20, total - offset)), start=offset, center=center)

    return answer


@dataclass
class ParkedTransport(ScriptedTransport):
    """A ``ScriptedTransport`` that answers nothing until ``release`` is set."""

    release: asyncio.Event = field(default_factory=asyncio.Event)
    arrived: int = 0
    """Requests received so far, parked ones included."""

    async def get(
        self, url: str, params: Mapping[str, str], *, timeout_s: float, proxy: Proxy | None = None
    ) -> TransportResponse:
        """Park until released, then answer like a ``ScriptedTransport``."""
        self.arrived += 1
        await self.release.wait()
        return await super().get(url, params, timeout_s=timeout_s, proxy=proxy)


# ---------------------------------------------------------------- scripted browser


@dataclass
class PageScript:
    """What a ``ScriptedPage`` shows. Lists are consumed per call, the last value repeating.

    A ``None`` in ``metrics`` or ``states`` is a read that answers nothing (``None``), as the
    Playwright adapter does for a script error or a page stuck between documents.
    """

    states: list[str | None] = field(default_factory=lambda: [None])
    metrics: list[dict[str, object] | None] = field(default_factory=list)
    probes: list[dict[str, object]] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    content: str = "<html><body>maps</body></html>"
    status: int | None = 200
    nav_timeouts: int = 0
    nav_failures: int = 0
    """Navigations that fail without an answer (refused connection, proxy failure)."""
    on_goto: Callable[[], None] | None = None
    """Runs on every navigation before it answers, e.g. to make it cost time."""
    url_after_goto: str | None = None
    user_agent: str = CHROME_UA
    responses_on_scroll: list[list[MapsResponse]] = field(default_factory=list)
    requests_on_scroll: list[list[str]] = field(default_factory=list)
    """URLs of matching search requests each scroll starts, whose answer is still to come."""
    late_cards: bool = False
    """The feed appears before its cards: the first reading reports none, later ones the cards."""
    on_evaluate: Callable[[], None] | None = None
    """Runs before every script evaluation, e.g. to make each read cost time on the fake clock."""
    closed: bool = False
    on_click: Callable[["ScriptedPage"], None] | None = None
    fetches: list[object] = field(default_factory=list)
    """Answers of the in-page fetch, one per call; ``None`` is an evaluate that gave up."""
    fetch_args: list[object] = field(default_factory=list)
    aborts: int = 0
    """How often the in-page fetch left running was aborted from Python."""
    gate: asyncio.Event | None = None
    """While unset the page answers no script at all (a parked or very slow page)."""
    on_close: Callable[["ScriptedPage"], None] | None = None
    """Runs when the page is closed; handy to let a parked page continue at that moment."""
    on_state: Callable[["ScriptedPage"], None] | None = None
    """Runs right after a state read answered; lets a page act on a sibling mid-read."""
    click_controls: list[list[dict[str, object]]] = field(default_factory=list)
    """The controls the page shows when a click script runs, one list per click. Unset: the
    controls of the last consent probe (the DOM did not change in between)."""


@dataclass
class FakeRequest:
    """A network request started by the page."""

    url: str


def _take[T](items: list[T]) -> T:
    return items.pop(0) if len(items) > 1 else items[0]


class ScriptedPage:
    """A ``MapsPage`` driven by a ``PageScript``; records navigation and closes."""

    def __init__(self, script: PageScript) -> None:
        self.script = script
        self._url = "about:blank"
        self.gotos: list[str] = []
        self.reloads = 0
        self.timeouts: list[float] = []
        """``timeout_s`` of every ``goto`` and ``reload``, in order."""
        self.clicks: list[int] = []
        self.handlers: list[Callable[[MapsResponse], None]] = []
        self.request_handlers: list[Callable[[MapsRequest], None]] = []
        self.failed_handlers: list[Callable[[MapsRequest], None]] = []
        self.closed = False
        self.aborted = False
        self.sighted = False
        """Whether the feed was seen on this page already (see ``PageScript.late_cards``)."""
        self.shown: Sequence[object] = []
        """The controls the page shows now (updated by every consent probe)."""

    @property
    def url(self) -> str:
        return self._url

    def abort(self) -> None:
        """Its context was closed under it; like Chrome, the page then refuses every use."""
        self.aborted = True

    def set_url(self, url: str) -> None:
        """Move the page (e.g. a redirect)."""
        self._url = url

    async def goto(self, url: str, *, timeout_s: float) -> int | None:
        assert timeout_s > 0
        self._check()
        self.gotos.append(url)
        self.timeouts.append(timeout_s)
        if self.script.on_goto is not None:
            self.script.on_goto()
        if self.script.nav_failures > 0:
            self.script.nav_failures -= 1
            raise NavigationFailedError
        if self.script.nav_timeouts > 0:
            self.script.nav_timeouts -= 1
            raise NavigationTimeoutError
        self._url = self.script.url_after_goto or url
        return self.script.status

    async def reload(self, *, timeout_s: float) -> int | None:
        assert timeout_s > 0
        self._check()
        self.reloads += 1
        self.timeouts.append(timeout_s)
        return self.script.status

    async def evaluate(self, script: str, arg: object = None) -> object:  # noqa: PLR0911  # one branch per page script
        if self.script.gate is not None:
            await self.script.gate.wait()
        self._check()
        if self.script.on_evaluate is not None:
            self.script.on_evaluate()
        if script in (IN_PAGE_FETCH, IN_PAGE_ABORT):
            return self._transport_script(script, arg)
        if script == STATE_READER:
            value = _take(self.script.states)
            if self.script.on_state is not None:
                self.script.on_state(self)
            return value
        if script == FEED_METRICS:
            return self._metrics(scroll=arg is True)
        if script == CONSENT_PROBE:
            if not self.script.probes:
                return None
            chosen: dict[str, object] = _take(self.script.probes)
            controls = chosen.get("controls")
            self.shown = controls if isinstance(controls, list) else []
            probe = dict(chosen)
            probe["url"] = self._url
            return probe
        if script == CONSENT_CLICK:
            assert isinstance(arg, list)
            return self._click(arg)
        if script == LINK_HARVEST:
            return list(self.script.links)
        if script == READ_USER_AGENT:
            return self.script.user_agent
        msg = "unexpected script"
        raise AssertionError(msg)

    def _transport_script(self, script: str, arg: object) -> object:
        if script == IN_PAGE_ABORT:
            self.script.aborts += 1
            return True
        self.script.fetch_args.append(arg)
        assert isinstance(arg, list)
        if arg[1] >= EVALUATE_TIMEOUT_S * 1000:
            return None  # the evaluate cap gave up before the page's own timeout could fire
        return self.script.fetches.pop(0)

    def _click(self, arg: list[object]) -> object:
        """What ``CONSENT_CLICK`` does on the page as it is now: click, or refuse."""
        assert isinstance(arg[1], int)
        index, expected = arg[1], arg[2]
        if self.script.click_controls:
            self.shown = self.script.click_controls.pop(0)
        controls = [c for c in self.shown if isinstance(c, Mapping) and c.get("index") == index]
        if not controls or controls[0].get("text") != expected:
            return False  # the element at that index is gone or now carries another label
        self.clicks.append(index)
        if self.script.on_click is not None:
            self.script.on_click(self)
        return True

    def _metrics(self, *, scroll: bool) -> dict[str, object] | None:
        if not self.script.metrics:
            return {"feed": False, "height": 0, "cards": 0, "end_marker": False, "url": self._url}
        readings: list[dict[str, object] | None] = self.script.metrics
        if scroll and len(readings) > 1:
            readings.pop(0)  # a scroll moves the feed to its next reading
        value = readings[0]
        if scroll and self.script.responses_on_scroll:
            for response in self.script.responses_on_scroll.pop(0):
                for handler in self.handlers:
                    handler(response)
        if scroll and self.script.requests_on_scroll:
            for url in self.script.requests_on_scroll.pop(0):
                for handler in self.request_handlers:
                    handler(FakeRequest(url))
        if value is None:
            return None
        reading = {"url": self._url, **dict(value)}
        if not scroll and self.script.late_cards and not self.sighted:
            self.sighted = True  # the feed just appeared; its cards are still being rendered
            return {**reading, "cards": 0}
        return reading

    async def content(self) -> str:
        self._check()
        return self.script.content

    def on_response(self, handler: Callable[[MapsResponse], None]) -> None:
        self.handlers.append(handler)

    def on_request(self, handler: Callable[[MapsRequest], None]) -> None:
        self.request_handlers.append(handler)

    def on_request_failed(self, handler: Callable[[MapsRequest], None]) -> None:
        self.failed_handlers.append(handler)

    def deliver(self, response: MapsResponse) -> None:
        """The network answers a request that was in flight."""
        for handler in self.handlers:
            handler(response)

    def fail_request(self, url: str) -> None:
        """A request that was in flight fails or is aborted."""
        for handler in self.failed_handlers:
            handler(FakeRequest(url))

    async def close(self) -> None:
        self.closed = True
        if self.script.on_close is not None:
            self.script.on_close(self)

    def _check(self) -> None:
        if self.script.closed or self.aborted:
            raise PageClosedError


def feed(height: int, cards: int, *, end: bool = False) -> dict[str, object]:
    """One feed reading."""
    return {"feed": True, "height": height, "cards": cards, "end_marker": end}


@dataclass
class FakeResponse:
    """A captured network response."""

    url: str
    status: int
    body: str | None

    async def text(self) -> str:
        if self.body is None:
            msg = "body gone"
            raise RuntimeError(msg)
        return self.body


class FakeContext:
    """A context handing out scripted pages."""

    def __init__(self, browser: "FakeBrowser", options: ContextOptions) -> None:
        self.browser = browser
        self.options = options
        self.pages: list[ScriptedPage] = []
        self.closed = False

    async def new_page(self) -> MapsPage:
        if self.closed:
            raise PageClosedError
        page = ScriptedPage(self.browser.next_script())
        self.pages.append(page)
        return page

    async def close(self) -> None:
        self.closed = True
        for page in self.pages:
            page.abort()


class FakeBrowser:
    """A browser whose pages follow ``scripts`` in order (the last repeating)."""

    def __init__(self, scripts: list[PageScript]) -> None:
        self.scripts = scripts
        self.contexts: list[FakeContext] = []
        self.closed = False

    def next_script(self) -> PageScript:
        return _take(self.scripts)

    async def new_context(self, options: ContextOptions) -> ContextHandle:
        context = FakeContext(self, options)
        self.contexts.append(context)
        return context

    async def close(self) -> None:
        self.closed = True


class FakeLauncher:
    """Launches ``FakeBrowser``s; the first page of each browser answers the UA probe."""

    def __init__(self, scripts: list[PageScript], *, user_agent: str = CHROME_UA) -> None:
        self.scripts = scripts
        self.user_agent = user_agent
        self.browsers: list[FakeBrowser] = []
        self.modes: list[str] = []
        self.closed = False

    async def launch(self, mode: str) -> BrowserHandle:
        self.modes.append(mode)
        ua_page = PageScript(user_agent=self.user_agent)
        browser = FakeBrowser([ua_page, *self.scripts])
        self.browsers.append(browser)
        return browser

    async def aclose(self) -> None:
        self.closed = True


def make_manager(
    rig: Rig, scripts: list[PageScript], **kwargs: str
) -> tuple[BrowserManager, FakeLauncher]:
    """A manager over a ``FakeLauncher``."""
    launcher = FakeLauncher(scripts, **kwargs)
    return BrowserManager(rig.deps.tuning, rig.clock, launcher), launcher


def state_of(count: int, *, start: int = 0, center: GeoPoint | None = CENTER) -> str:
    """A search payload as the state reader returns it."""
    return search_body(synth_records(count, start=start, center=center))
