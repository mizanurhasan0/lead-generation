"""Playwright adapters for the browser seam of ``browser.py`` (02-maps.md section 4.6).

They wrap the installed Chrome's objects. Nothing here sets a user agent, patches ``navigator``
or adds an init script (02 §0 rule 3); Chrome is always launched headed (ADR-0003).
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlsplit

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    ProxySettings,
    Request,
    Route,
    ViewportSize,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Response as PlaywrightResponse
from playwright.async_api import TimeoutError as PlaywrightTimeout

from leadatlas.domain import ConfigError, Proxy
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
from leadatlas.maps.tuning import OFFSCREEN_ARGS, BrowserModeName

BLOCKED_RESOURCES = frozenset({"image", "media", "font"})
"""02 §4.6: aborted; scripts, styles and XHR are required for Maps to work."""
CHROME_CHANNEL = "chrome"
EVALUATE_TIMEOUT_S = 10.0
"""Bound on one in-page script or HTML read; a page stuck mid-navigation reads as "nothing"."""


def launch_args(mode: BrowserModeName) -> list[str]:
    """Chrome command-line arguments of a browser mode (02 §9)."""
    args: Sequence[str] = OFFSCREEN_ARGS if mode == "headed_offscreen" else ()
    return list(args)


def playwright_proxy(proxy: Proxy) -> ProxySettings:
    """A Playwright proxy; credentials go in their own fields, never in the server URL."""
    parts = urlsplit(proxy.url.get_secret_value())
    server = f"{parts.scheme}://{parts.hostname}" + ("" if parts.port is None else f":{parts.port}")
    result = ProxySettings(server=server)
    if parts.username is not None:
        result["username"] = parts.username
    if parts.password is not None:
        result["password"] = parts.password
    return result


def should_block(resource_type: str) -> bool:
    """Whether a request of ``resource_type`` is aborted (images, media, fonts)."""
    return resource_type in BLOCKED_RESOURCES


async def route_resources(route: Route, request: Request) -> None:
    """Context route handler: abort heavy resources, pass the rest on (``fallback``)."""
    try:
        if should_block(request.resource_type):
            await route.abort()
        else:
            await route.fallback()
    except PlaywrightError:
        return  # the page went away while the request was in flight


def _closed(exc: PlaywrightError) -> bool:
    text = str(exc).lower()
    return "closed" in text or ("target" in text and "crash" in text)


class PlaywrightMapsPage:
    """``MapsPage`` over a Playwright ``Page``."""

    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def url(self) -> str:
        """The current URL."""
        return self._page.url

    async def goto(self, url: str, *, timeout_s: float) -> int | None:
        """Navigate; ``NavigationError`` or ``PageClosedError`` on failure."""
        return await self._navigate(
            self._page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
        )

    async def reload(self, *, timeout_s: float) -> int | None:
        """Reload; ``NavigationError`` or ``PageClosedError`` on failure."""
        return await self._navigate(
            self._page.reload(wait_until="domcontentloaded", timeout=timeout_s * 1000)
        )

    async def _navigate(self, step: Awaitable[PlaywrightResponse | None]) -> int | None:
        try:
            response = await step
        except PlaywrightTimeout as exc:
            raise NavigationTimeoutError from exc
        except PlaywrightError as exc:
            text = str(exc).lower()
            # Chrome's own network errors name a lost connection "closed" too
            # (ERR_CONNECTION_CLOSED): for them only the page can say it is gone.
            network = "net::err_" in text
            if self._page.is_closed() or (not network and _closed(exc)):
                raise PageClosedError from exc
            if "timed_out" in text:
                raise NavigationTimeoutError from exc
            raise NavigationFailedError from exc
        return None if response is None else response.status

    async def evaluate(self, script: str, arg: object = None) -> object:
        """Evaluate; ``PageClosedError`` when the page is gone, ``None`` on a script error or
        when the page is stuck between documents for ``EVALUATE_TIMEOUT_S``."""
        try:
            async with asyncio.timeout(EVALUATE_TIMEOUT_S):
                result: object = await self._page.evaluate(script, arg)
        except TimeoutError:
            return None
        except PlaywrightError as exc:
            if _closed(exc) or self._page.is_closed():
                raise PageClosedError from exc
            return None  # navigation raced the script; callers poll again
        return result

    async def content(self) -> str:
        """The HTML; ``PageClosedError`` when the page is gone, ``""`` while navigating."""
        try:
            async with asyncio.timeout(EVALUATE_TIMEOUT_S):
                return await self._page.content()
        except TimeoutError:
            return ""
        except PlaywrightError as exc:
            if _closed(exc) or self._page.is_closed():
                raise PageClosedError from exc
            return ""

    def on_request(self, handler: Callable[[MapsRequest], None]) -> None:
        """Forward every request the page starts to ``handler``."""
        self._page.on("request", handler)

    def on_request_failed(self, handler: Callable[[MapsRequest], None]) -> None:
        """Forward every failed or aborted request to ``handler``."""
        self._page.on("requestfailed", handler)

    def on_response(self, handler: Callable[[MapsResponse], None]) -> None:
        """Forward every response to ``handler``."""
        self._page.on("response", handler)

    async def close(self) -> None:
        """Close the tab."""
        try:
            await self._page.close()
        except PlaywrightError:
            return  # already closed with its context


class PlaywrightContext:
    """``ContextHandle`` over a Playwright ``BrowserContext``."""

    def __init__(self, context: BrowserContext) -> None:
        self.raw = context

    async def new_page(self) -> MapsPage:
        """Open a tab; ``PageClosedError`` when the context is gone."""
        try:
            return PlaywrightMapsPage(await self.raw.new_page())
        except PlaywrightError as exc:
            raise PageClosedError from exc

    async def close(self) -> None:
        """Close the context."""
        try:
            await self.raw.close()
        except PlaywrightError:
            return


type ContextHook = Callable[[BrowserContext], Awaitable[None]]
"""Runs on every new context before resource blocking; tests install fixture routes here."""


class PlaywrightBrowser:
    """``BrowserHandle`` over a Playwright ``Browser``."""

    def __init__(self, browser: Browser, hook: ContextHook | None) -> None:
        self._browser = browser
        self._hook = hook

    async def new_context(self, options: ContextOptions) -> ContextHandle:
        """Create a context; image, media and font requests are aborted.

        ``PageClosedError`` when the browser is gone.
        """
        width, height = options.viewport
        # Never user_agent (02 §4.6): the installed Chrome's own UA is the only one we send.
        try:
            context = await self._browser.new_context(
                locale=options.locale,
                viewport=ViewportSize(width=width, height=height),
                proxy=None if options.proxy is None else playwright_proxy(options.proxy),
            )
            if self._hook is not None:
                await self._hook(context)
            await context.route("**/*", route_resources)
        except PlaywrightError as exc:
            raise PageClosedError from exc  # the browser went away under us
        return PlaywrightContext(context)

    async def close(self) -> None:
        """Close the browser."""
        try:
            await self._browser.close()
        except PlaywrightError:
            return


class PlaywrightLauncher:
    """``BrowserLauncher`` for the installed Google Chrome (``channel="chrome"``)."""

    def __init__(self, *, hook: ContextHook | None = None) -> None:
        self._hook = hook
        self._driver: Playwright | None = None

    async def launch(self, mode: BrowserModeName) -> BrowserHandle:
        """Start the driver if needed and launch Chrome headed."""
        from playwright.async_api import async_playwright  # noqa: PLC0415  # starts a process

        try:
            if self._driver is None:
                self._driver = await async_playwright().start()
            browser = await self._driver.chromium.launch(
                channel=CHROME_CHANNEL, headless=False, args=launch_args(mode)
            )
        except PlaywrightError as exc:
            # Missing Chrome or no display: a deployment problem, not a remote condition.
            msg = (
                "cannot start the installed Google Chrome headed (is Chrome installed? a display?)"
            )
            raise ConfigError(msg) from exc
        return PlaywrightBrowser(browser, self._hook)

    async def aclose(self) -> None:
        """Stop the Playwright driver."""
        driver, self._driver = self._driver, None
        if driver is not None:
            await driver.stop()
