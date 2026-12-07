"""The browser seam: ``MapsPage`` and friends as Protocols (02-maps.md section 4.6).

Collectors depend only on these, so unit tests drive them with scripted fakes. The Playwright
adapters are in ``browser_playwright.py``.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from leadatlas.domain import Proxy
from leadatlas.maps.tuning import VIEWPORT, BrowserModeName

LOCALE = "en-US"


class NavigationError(Exception):
    """``goto`` or ``reload`` did not produce a document."""


class NavigationTimeoutError(NavigationError):
    """``goto`` or ``reload`` did not reach ``domcontentloaded`` in time."""


class NavigationFailedError(NavigationError):
    """``goto`` or ``reload`` failed for another reason: refused connection, DNS, proxy."""


class BudgetSpentError(Exception):
    """The collect budget ran out before a step could answer: incomplete, never a block."""


class PageClosedError(Exception):
    """The page or its context was closed underneath us (cancellation, ``abort_active``)."""


class MapsRequest(Protocol):
    """A network request a page has started."""

    @property
    def url(self) -> str:
        """The request URL."""


class MapsResponse(Protocol):
    """A network response seen by a page."""

    @property
    def url(self) -> str:
        """The request URL."""

    @property
    def status(self) -> int:
        """The HTTP status."""

    async def text(self) -> str:
        """The body as text; raises when it cannot be read."""


class MapsPage(Protocol):
    """The slice of a browser tab the collectors use."""

    @property
    def url(self) -> str:
        """The current URL."""

    async def goto(self, url: str, *, timeout_s: float) -> int | None:
        """Navigate and wait for ``domcontentloaded``; return the document status."""

    async def reload(self, *, timeout_s: float) -> int | None:
        """Reload and wait for ``domcontentloaded``; return the document status."""

    async def evaluate(self, script: str, arg: object = None) -> object:
        """Run ``script`` (a JS function expression) with ``arg``; return its JSON result."""

    async def content(self) -> str:
        """The current HTML."""

    def on_request(self, handler: Callable[[MapsRequest], None]) -> None:
        """Call ``handler`` for every request the page starts; it must not raise."""

    def on_request_failed(self, handler: Callable[[MapsRequest], None]) -> None:
        """Call ``handler`` for every request that fails or is aborted; it must not raise."""

    def on_response(self, handler: Callable[[MapsResponse], None]) -> None:
        """Call ``handler`` for every response; it must not raise."""

    async def close(self) -> None:
        """Close the tab; idempotent."""


@dataclass(frozen=True, slots=True)
class ContextOptions:
    """Options of a new browser context. There is deliberately no user-agent field."""

    proxy: Proxy | None = None
    locale: str = LOCALE
    viewport: tuple[int, int] = VIEWPORT


class ContextHandle(Protocol):
    """A browser context: pages share its cookies (consent)."""

    async def new_page(self) -> MapsPage:
        """Open a new tab."""

    async def close(self) -> None:
        """Close the context and its pages."""


class BrowserHandle(Protocol):
    """A launched browser."""

    async def new_context(self, options: ContextOptions) -> ContextHandle:
        """Create a context with resource blocking installed."""

    async def close(self) -> None:
        """Close the browser."""


class BrowserLauncher(Protocol):
    """Starts Chrome; ``aclose`` stops the driver."""

    async def launch(self, mode: BrowserModeName) -> BrowserHandle:
        """Launch the installed Chrome headed (``ConfigError`` handling is the caller's)."""

    async def aclose(self) -> None:
        """Stop the driver process."""
