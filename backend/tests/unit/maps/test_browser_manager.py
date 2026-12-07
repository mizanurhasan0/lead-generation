"""BrowserManager lifecycle and the Playwright adapters' options (02-maps.md section 4.6)."""

import asyncio
import dataclasses
from typing import cast

import pytest
from playwright.async_api import Browser, Request, Route
from pydantic import SecretStr

from leadatlas.domain import ConfigError, Proxy
from leadatlas.maps.browser import ContextOptions
from leadatlas.maps.browser_manager import BrowserManager
from leadatlas.maps.browser_playwright import (
    PlaywrightBrowser,
    launch_args,
    playwright_proxy,
    route_resources,
    should_block,
)
from leadatlas.maps.tuning import MapsTuning
from tests.unit.maps.collector_support import PageScript, make_manager, make_rig

HEADLESS_UA = "Mozilla/5.0 (X11) AppleWebKit/537.36 HeadlessChrome/158.0.0.0 Safari/537.36"
PROXY = Proxy(url=SecretStr("http://user:pw@proxy.example:3128"), scheme="http", label="p")


async def test_launch_is_lazy_and_headed() -> None:
    rig = make_rig()
    manager, launcher = make_manager(rig, [PageScript()])
    assert launcher.browsers == []
    assert "Chrome/158" in await manager.user_agent()
    assert launcher.modes == ["headed_offscreen"]
    await manager.user_agent()
    assert len(launcher.browsers) == 1


async def test_headless_ua_rejected() -> None:
    manager, launcher = make_manager(make_rig(), [PageScript()], user_agent=HEADLESS_UA)
    with pytest.raises(ConfigError):
        async with manager.session(proxy=None):
            pass
    assert launcher.browsers[0].closed


async def test_context_reused_then_retired_by_uses() -> None:
    rig = make_rig(MapsTuning(context_max_uses=2))
    manager, launcher = make_manager(rig, [PageScript()])
    seen = []
    for _ in range(3):
        async with manager.session(proxy=None) as session:
            page = await session.new_page()
            seen.append(launcher.browsers[0].contexts[-1])
        assert page.closed  # type: ignore[attr-defined]
    contexts = launcher.browsers[0].contexts[1:]  # [0] answered the UA probe
    assert len(contexts) == 2
    assert contexts[0].closed and not contexts[1].closed


async def test_context_retired_by_age_and_block() -> None:
    rig = make_rig(MapsTuning(context_max_age_s=10))
    manager, launcher = make_manager(rig, [PageScript()])
    async with manager.session(proxy=None):
        pass
    rig.clock.advance(11)
    async with manager.session(proxy=None) as session:
        session.retire()
    contexts = launcher.browsers[0].contexts[1:]
    assert [c.closed for c in contexts] == [True, True]


async def test_contexts_are_per_proxy() -> None:
    manager, launcher = make_manager(make_rig(), [PageScript()])
    async with manager.session(proxy=None):
        pass
    async with manager.session(proxy=PROXY):
        pass
    contexts = launcher.browsers[0].contexts[1:]
    assert [c.options.proxy for c in contexts] == [None, PROXY]


async def test_close_contexts_and_aclose() -> None:
    manager, launcher = make_manager(make_rig(), [PageScript()])
    async with manager.session(proxy=None):
        assert await manager.close_contexts() == 1
    assert await manager.abort_active() == 0
    await manager.aclose()
    assert launcher.browsers[0].closed
    assert launcher.closed


async def test_browser_recycled_after_max_pages() -> None:
    rig = make_rig(MapsTuning(browser_max_pages=2))
    manager, launcher = make_manager(rig, [PageScript()])
    async with manager.session(proxy=None) as session:
        await session.new_page()
        await session.new_page()
    assert launcher.browsers[0].closed
    async with manager.session(proxy=None):
        pass
    assert len(launcher.browsers) == 2


async def _session_cut_inside_its_page_close(manager: BrowserManager) -> None:
    """A session whose task is cancelled, and cancelled again while its page is being closed."""
    async with manager.session(proxy=None) as session:
        page = await session.new_page()

        async def close_hit_by_cancellation() -> None:
            raise asyncio.CancelledError

        page.close = close_hit_by_cancellation  # type: ignore[method-assign]  # stands in for Chrome
        raise asyncio.CancelledError


async def test_slot_is_released_when_cancellation_hits_the_page_close() -> None:
    """The release must run even then: the context is closed, not left leased for good."""
    manager, launcher = make_manager(make_rig(), [PageScript()])
    task = asyncio.create_task(_session_cut_inside_its_page_close(manager))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert launcher.browsers[0].contexts[1].closed  # a page may be open: closed, never pooled
    async with manager.session(proxy=None):
        pass
    assert len(launcher.browsers) == 1  # the same Chrome still hands out contexts


async def test_recycle_still_happens_after_a_release_under_cancellation() -> None:
    """A slot never released would keep the active count at one and the browser would never be
    recycled."""
    manager, launcher = make_manager(make_rig(MapsTuning(browser_max_pages=1)), [PageScript()])
    task = asyncio.create_task(_session_cut_inside_its_page_close(manager))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert launcher.browsers[0].closed


async def test_permanent_transport_session_does_not_block_the_recycle() -> None:
    """The in-page transport's session lives as long as the process; it is not a running search."""
    manager, launcher = make_manager(make_rig(MapsTuning(browser_max_pages=2)), [PageScript()])
    async with manager.session(proxy=None, purpose="transport"):
        async with manager.session(proxy=None) as search:
            await search.new_page()
            await search.new_page()
        assert launcher.browsers[0].closed  # recycled although the transport session is open
    assert launcher.browsers[0].contexts[1].closed  # its context went with the old browser


def test_no_user_agent_override() -> None:
    assert "user_agent" not in {f.name for f in dataclasses.fields(ContextOptions)}
    assert launch_args("headed_offscreen") == [
        "--window-position=-2400,-2400",
        "--window-size=1280,900",
    ]
    assert launch_args("headed") == []


class _RawBrowser:
    def __init__(self) -> None:
        self.kwargs: dict[str, object] = {}

    async def new_context(self, **kwargs: object) -> object:
        self.kwargs = kwargs
        return _RawContext()


class _RawContext:
    def __init__(self) -> None:
        self.routes: list[str] = []

    async def route(self, pattern: str, _handler: object) -> None:
        self.routes.append(pattern)


async def test_context_options_passed_to_playwright() -> None:
    raw = _RawBrowser()
    await PlaywrightBrowser(cast("Browser", raw), None).new_context(ContextOptions(proxy=PROXY))
    assert set(raw.kwargs) == {"locale", "viewport", "proxy"}
    assert raw.kwargs["locale"] == "en-US"
    assert raw.kwargs["viewport"] == {"width": 1280, "height": 900}


def test_playwright_proxy_keeps_credentials_out_of_server() -> None:
    assert playwright_proxy(PROXY) == {
        "server": "http://proxy.example:3128",
        "username": "user",
        "password": "pw",
    }
    bare = Proxy(url=SecretStr("socks5://10.0.0.1"), scheme="socks5", label="b")
    assert playwright_proxy(bare) == {"server": "socks5://10.0.0.1"}


class _Route:
    def __init__(self) -> None:
        self.action = ""

    async def abort(self) -> None:
        self.action = "abort"

    async def fallback(self) -> None:
        self.action = "fallback"


class _Request:
    def __init__(self, resource_type: str) -> None:
        self.resource_type = resource_type


@pytest.mark.parametrize(
    ("resource_type", "action"),
    [
        ("image", "abort"),
        ("media", "abort"),
        ("font", "abort"),
        ("script", "fallback"),
        ("stylesheet", "fallback"),
        ("xhr", "fallback"),
        ("fetch", "fallback"),
        ("document", "fallback"),
    ],
)
async def test_resource_blocking(resource_type: str, action: str) -> None:
    route = _Route()
    await route_resources(cast("Route", route), cast("Request", _Request(resource_type)))
    assert route.action == action
    assert should_block(resource_type) is (action == "abort")
