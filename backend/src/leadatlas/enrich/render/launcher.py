"""Starts the installed Google Chrome through Playwright (04-enrich.md section 3).

The website renderer runs headless (decisions-phase1 S2: only Google needs headed Chrome) and
never changes the browser's user agent.
"""

from typing import cast

from playwright.async_api import Browser, Playwright, async_playwright

from leadatlas.enrich.render.browser import BrowserLike

# Traffic that would not go through the egress proxy is switched off at the source:
# WebRTC may use UDP only through a proxy (there is none for UDP, so STUN and TURN over UDP
# never leave Chrome), and QUIC (HTTP/3, WebTransport) is disabled.
CHROME_ARGS = (
    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--disable-quic",
)


class PlaywrightLauncher:
    """``BrowserLauncher`` for ``channel="chrome"``, headless."""

    def __init__(self, *, channel: str = "chrome") -> None:
        self._channel = channel
        self._driver: Playwright | None = None
        self._browser: Browser | None = None

    async def launch(self) -> BrowserLike:
        """Start (or restart) Chrome; raises Playwright's error when it cannot start."""
        if self._driver is None:
            self._driver = await async_playwright().start()
        if self._browser is not None:
            await self._close_browser()
        # Every context sets its own proxy (the render's egress proxy); the bogus global one
        # makes a context without it fail closed instead of going direct.
        self._browser = await self._driver.chromium.launch(
            channel=self._channel,
            headless=True,
            proxy={"server": "http://per-context"},
            args=list(CHROME_ARGS),
        )
        # Boundary cast: Playwright's overloaded signatures are wider than our Protocol slice.
        return cast("BrowserLike", self._browser)

    async def _close_browser(self) -> None:
        browser, self._browser = self._browser, None
        if browser is not None and browser.is_connected():
            await browser.close()

    async def aclose(self) -> None:
        """Close the browser and stop the Playwright driver."""
        await self._close_browser()
        driver, self._driver = self._driver, None
        if driver is not None:
            await driver.stop()
