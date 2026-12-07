"""Playwright adapters over recording fakes: error mapping and closing (no Chrome needed)."""

import asyncio
from typing import cast

import pytest
from playwright.async_api import Browser, BrowserContext, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from leadatlas.maps import browser_playwright
from leadatlas.maps.browser import (
    ContextOptions,
    NavigationFailedError,
    NavigationTimeoutError,
    PageClosedError,
)
from leadatlas.maps.browser_playwright import (
    PlaywrightBrowser,
    PlaywrightContext,
    PlaywrightLauncher,
    PlaywrightMapsPage,
    route_resources,
)
from leadatlas.maps.fast import FastCollector
from leadatlas.maps.tuning import MapsTuning
from tests.unit.maps.collector_support import ScriptedTransport, make_query, make_rig, page_reply


class _Response:
    status = 201


class _Page:
    def __init__(self, error: BaseException | None = None, *, closed: bool = False) -> None:
        self.error = error
        self.closed = closed
        self.url = "https://www.google.com/maps"
        self.handlers: list[object] = []

    async def _step(self) -> object:
        if self.error is not None:
            raise self.error
        return _Response()

    async def goto(self, _url: str, **_: object) -> object:
        return await self._step()

    async def reload(self, **_: object) -> object:
        return await self._step()

    async def evaluate(self, script: str, arg: object) -> object:
        await self._step()
        return {"script": script, "arg": arg}

    async def content(self) -> str:
        await self._step()
        return "<html>"

    def is_closed(self) -> bool:
        return self.closed

    def on(self, event: str, handler: object) -> None:
        self.handlers.append((event, handler))

    async def close(self) -> None:
        if self.error is not None:
            raise self.error


def _wrap(page: _Page) -> PlaywrightMapsPage:
    return PlaywrightMapsPage(cast("Page", page))


async def test_page_happy_path() -> None:
    page = _Page()
    wrapped = _wrap(page)
    assert wrapped.url == "https://www.google.com/maps"
    assert await wrapped.goto("u", timeout_s=1) == 201
    assert await wrapped.reload(timeout_s=1) == 201
    assert await wrapped.evaluate("s", 1) == {"script": "s", "arg": 1}
    assert await wrapped.content() == "<html>"
    wrapped.on_response(lambda _r: None)
    assert page.handlers[0][0] == "response"  # type: ignore[index]
    await wrapped.close()


async def test_navigation_errors_are_mapped() -> None:
    with pytest.raises(NavigationTimeoutError):
        await _wrap(_Page(PlaywrightTimeout("slow"))).goto("u", timeout_s=1)
    with pytest.raises(NavigationFailedError):
        await _wrap(_Page(PlaywrightError("net::ERR_ABORTED"))).reload(timeout_s=1)
    with pytest.raises(PageClosedError):
        await _wrap(_Page(PlaywrightError("Target page, context or browser has been closed"))).goto(
            "u", timeout_s=1
        )


@pytest.mark.parametrize(
    ("message", "error"),
    [
        ("net::ERR_CONNECTION_REFUSED at u", NavigationFailedError),
        ("net::ERR_PROXY_CONNECTION_FAILED at u", NavigationFailedError),
        ("net::ERR_CONNECTION_CLOSED at u", NavigationFailedError),  # not a closed page
        ("net::ERR_CONNECTION_TIMED_OUT at u", NavigationTimeoutError),
    ],
)
async def test_network_errors_are_not_all_timeouts(message: str, error: type[Exception]) -> None:
    with pytest.raises(error):
        await _wrap(_Page(PlaywrightError(message))).goto("u", timeout_s=1)


async def test_network_error_on_a_closed_page_is_page_closed() -> None:
    page = _Page(PlaywrightError("net::ERR_ABORTED; maybe frame was detached?"), closed=True)
    with pytest.raises(PageClosedError):
        await _wrap(page).goto("u", timeout_s=1)


async def test_evaluate_and_content_errors() -> None:
    racing = _wrap(_Page(PlaywrightError("Execution context was destroyed")))
    assert await racing.evaluate("s") is None
    assert await racing.content() == ""
    gone = _wrap(_Page(PlaywrightError("boom"), closed=True))
    with pytest.raises(PageClosedError):
        await gone.evaluate("s")
    with pytest.raises(PageClosedError):
        await gone.content()
    await gone.close()  # swallowed: already closed


async def test_stuck_evaluate_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_playwright, "EVALUATE_TIMEOUT_S", 0.01)

    class Stuck(_Page):
        async def _step(self) -> object:
            await asyncio.Event().wait()
            return None  # pragma: no cover

    assert await _wrap(Stuck()).evaluate("s") is None
    assert await _wrap(Stuck()).content() == ""


class _Context:
    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.routes: list[str] = []

    async def new_page(self) -> object:
        if self.error is not None:
            raise self.error
        return _Page()

    async def close(self) -> None:
        if self.error is not None:
            raise self.error

    async def route(self, pattern: str, _handler: object) -> None:
        self.routes.append(pattern)


async def test_context_adapter() -> None:
    context = PlaywrightContext(cast("BrowserContext", _Context()))
    assert isinstance(await context.new_page(), PlaywrightMapsPage)
    await context.close()
    broken = PlaywrightContext(cast("BrowserContext", _Context(PlaywrightError("closed"))))
    with pytest.raises(PageClosedError):
        await broken.new_page()
    await broken.close()


class _Browser:
    def __init__(self) -> None:
        self.context = _Context()

    async def new_context(self, **_: object) -> object:
        return self.context

    async def close(self) -> None:
        raise PlaywrightError("already closed")


async def test_browser_adapter_runs_hook_then_blocks_resources() -> None:
    order: list[str] = []

    async def hook(_context: BrowserContext) -> None:
        order.append("hook")

    raw = _Browser()
    browser = PlaywrightBrowser(cast("Browser", raw), hook)
    await browser.new_context(ContextOptions())
    assert order == ["hook"]
    assert raw.context.routes == ["**/*"]
    await browser.close()


async def test_launcher_aclose_without_driver() -> None:
    await PlaywrightLauncher().aclose()


async def test_route_handler_survives_a_closed_page() -> None:
    class Route:
        async def fallback(self) -> None:
            raise PlaywrightError("closed")

    class Request:
        resource_type = "script"

    await route_resources(cast("object", Route()), cast("object", Request()))  # type: ignore[arg-type]


async def test_fast_control_search_runs_on_the_limit() -> None:
    rig = make_rig(MapsTuning(empty_streak_limit=1))
    transport = ScriptedTransport().add(page_reply(20), page_reply(1, start=20))
    collector = FastCollector(rig.deps, transport)
    await collector.collect(make_query())
    transport.add(page_reply(0), page_reply(15))
    result = await collector.collect(make_query(keyword="empty"))
    assert result.block is None
    assert "empty_control_passed" in result.warnings
    transport.add(page_reply(0), page_reply(2))
    result = await collector.collect(make_query(keyword="empty"))
    assert result.block is not None and result.block.detail == "control_failed"
