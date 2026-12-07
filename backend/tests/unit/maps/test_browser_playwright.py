"""Failure mapping of the Playwright adapters that needs no real Chrome."""

from typing import cast

import pytest
from playwright.async_api import Browser
from playwright.async_api import Error as PlaywrightError

from leadatlas.maps.browser import ContextOptions, PageClosedError
from leadatlas.maps.browser_playwright import PlaywrightBrowser


class _GoneBrowser:
    async def new_context(self, **_options: object) -> None:
        raise PlaywrightError("Target page, context or browser has been closed")


async def test_new_context_on_a_closed_browser_is_page_closed() -> None:
    browser = PlaywrightBrowser(cast("Browser", _GoneBrowser()), None)
    with pytest.raises(PageClosedError):
        await browser.new_context(ContextOptions())
