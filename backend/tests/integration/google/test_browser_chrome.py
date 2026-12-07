"""BrowserCollector in real headed (off-screen) Chrome; every request is fulfilled by Playwright
routing from fixture payloads (``conftest.py``), so no test opens a real Google URL. ``browser``.
"""

import asyncio
import subprocess

import pytest
from playwright.async_api import Request, Route

from leadatlas.domain import BlockKind, PlaceSource
from tests.integration.google.conftest import Chrome
from tests.unit.maps.collector_support import make_query

pytestmark = pytest.mark.browser


async def test_installed_chrome_is_headed(chrome: Chrome) -> None:
    agent = await chrome.manager.user_agent()
    assert "Chrome/" in agent
    assert "HeadlessChrome" not in agent


async def test_scroll_to_end_marker_with_capture(chrome: Chrome) -> None:
    result = await chrome.collector.collect(make_query())
    assert result.block is None, result.block
    assert len(result.places) == 65
    assert not result.saturated
    assert result.pages_fetched == 4  # the state (first 20) and three scroll responses
    sources = {p.source for p in result.places}
    assert PlaceSource.SEARCH_XHR in sources
    assert PlaceSource.SEARCH_STATE in sources
    assert not any(url.endswith(".png") for url in chrome.maps.seen)  # images aborted
    assert chrome.launcher.launches == 1


async def test_consent_then_search(chrome: Chrome) -> None:
    chrome.maps.consent = True
    result = await chrome.collector.collect(make_query())
    assert chrome.maps.consent_posts == ["choice=reject"]
    assert result.block is None
    assert len(result.places) == 65


async def test_cancellation_leaves_no_chrome_process(chrome: Chrome) -> None:
    before = _chrome_processes()
    task = asyncio.create_task(chrome.collector.collect(make_query()))
    for _ in range(400):  # until the first scroll request was served
        if any("/search?tbm=map" in url for url in chrome.maps.seen):
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await chrome.manager.close_contexts() == 1  # released for reuse, still open
    await chrome.manager.aclose()
    for _ in range(50):
        if _chrome_processes() <= before:
            break
        await asyncio.sleep(0.1)
    assert _chrome_processes() <= before


async def test_blocked_scroll_response(chrome: Chrome) -> None:
    original = chrome.maps.handle

    async def sorry(route: Route, request: Request) -> None:
        if "/search?" in request.url:
            await route.fulfill(status=429, body="<html>unusual traffic</html>")
        else:
            await original(route, request)

    chrome.maps.handle = sorry  # type: ignore[method-assign]
    result = await chrome.collector.collect(make_query())
    assert result.block is not None
    assert result.block.kind is BlockKind.UNUSUAL_TRAFFIC
    assert len(result.places) == 20


async def test_limited_view_is_a_warning_only_in_real_chrome(chrome: Chrome) -> None:
    """Decision (a): every place comes back with a warning; Chrome is not relaunched."""
    chrome.maps.limited = True
    result = await chrome.collector.collect(make_query())
    assert "limited_view" in result.warnings
    assert result.block is None, result.block
    assert len(result.places) == 65
    assert all(p.review_count is None for p in result.places)
    assert chrome.launcher.launches == 1


async def test_consent_in_an_unknown_language_is_a_wall(chrome: Chrome) -> None:
    """Decision (b): Japanese buttons are outside the reject table: nothing is clicked."""
    chrome.maps.consent = True
    chrome.maps.consent_labels = ("すべて同意", "すべて拒否")
    result = await chrome.collector.collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.CONSENT_WALL
    assert result.places == ()
    assert chrome.maps.consent_posts == []


async def test_unlucky_business_name_in_the_feed_is_no_block(chrome: Chrome) -> None:
    """Decision (c): a Maps document's body lists businesses; their names are no block marker."""
    chrome.maps.unlucky_name = True
    result = await chrome.collector.collect(make_query())
    assert result.block is None, result.block
    assert len(result.places) == 65


async def test_block_marker_in_a_maps_title_still_blocks(chrome: Chrome) -> None:
    """Decision (c): a Maps document's ``<title>`` is still read for block markers."""
    chrome.maps.titled_block = True
    result = await chrome.collector.collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.UNUSUAL_TRAFFIC
    assert result.places == ()


def _chrome_processes() -> int:
    """Chrome processes started by Playwright (their profile dir names it)."""
    listing = subprocess.run(  # fixed argv, no shell
        ["/bin/ps", "-axo", "command"], capture_output=True, text=True, check=True
    ).stdout
    return sum(1 for line in listing.splitlines() if "playwright_chromiumdev_profile" in line)
