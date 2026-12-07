"""The small slice of the Playwright API the renderer uses, as Protocols.

The renderer is written against these so unit tests can drive it with recording fakes; the
real objects come from ``launcher.PlaywrightLauncher``. Only methods listed here may be called:
in particular no click, key, scroll, hover or form method exists on ``PageLike``.
"""

from collections.abc import Awaitable, Callable
from re import Pattern
from typing import Any, Literal, Protocol, TypedDict


class RemoteAddr(TypedDict):
    """Address a response was received from."""

    ipAddress: str
    port: int


class RequestLike(Protocol):
    """A network request seen by the route handler."""

    @property
    def url(self) -> str:
        """Return the request URL."""

    @property
    def resource_type(self) -> str:
        """Return Playwright's resource type (``document``, ``script``, ...)."""

    def is_navigation_request(self) -> bool:
        """Return whether the request drives a frame navigation."""


class RouteLike(Protocol):
    """An intercepted request that must be aborted, continued or fulfilled."""

    async def abort(self, error_code: str | None = None) -> None:
        """Abort the request."""

    async def continue_(self) -> None:
        """Send the request to the network unchanged."""


class ResponseLike(Protocol):
    """A received response."""

    @property
    def status(self) -> int:
        """Return the HTTP status."""

    @property
    def request(self) -> RequestLike:
        """Return the request that produced this response."""

    async def all_headers(self) -> dict[str, str]:
        """Return the headers with lower-case names."""

    async def server_addr(self) -> RemoteAddr | None:
        """Return the peer address, when known."""


class DialogLike(Protocol):
    """A JavaScript dialog (alert, confirm, prompt, beforeunload)."""

    async def dismiss(self) -> None:
        """Dismiss the dialog."""


class PageLike(Protocol):
    """A browser tab, without any input method."""

    @property
    def url(self) -> str:
        """Return the current URL."""

    def on(self, event: str, f: Callable[..., Any]) -> None:
        """Register an event handler."""

    async def goto(
        self,
        url: str,
        *,
        timeout: float,  # noqa: ASYNC109 - mirrors Playwright
        wait_until: Literal["domcontentloaded"],
    ) -> ResponseLike | None:
        """Navigate to ``url``."""

    async def content(self) -> str:
        """Return the serialized DOM."""

    async def wait_for_load_state(
        self,
        state: Literal["networkidle"],
        *,
        timeout: float,  # noqa: ASYNC109 - mirrors Playwright
    ) -> None:
        """Wait for the load state."""

    async def wait_for_function(
        self,
        expression: str,
        *,
        timeout: float,  # noqa: ASYNC109 - mirrors Playwright
    ) -> object:
        """Wait until ``expression`` is truthy."""


RouteHandler = Callable[[RouteLike, RequestLike], Awaitable[None]]


class WebSocketRouteLike(Protocol):
    """An intercepted WebSocket."""

    async def close(self) -> None:
        """Close it without ever connecting to the server."""


WebSocketHandler = Callable[[WebSocketRouteLike], Awaitable[None]]


class ContextLike(Protocol):
    """An isolated browser context."""

    async def route(self, url: str, handler: RouteHandler) -> None:
        """Intercept requests matching ``url``."""

    async def route_web_socket(self, url: Pattern[str], handler: WebSocketHandler) -> None:
        """Intercept WebSockets whose URL matches ``url``."""

    async def new_page(self) -> PageLike:
        """Open a tab."""

    async def close(self) -> None:
        """Close the context and its pages."""


class BrowserLike(Protocol):
    """A running browser."""

    def is_connected(self) -> bool:
        """Return whether the browser process is still reachable."""

    async def new_context(self, **options: Any) -> ContextLike:
        """Create a context with Playwright's ``new_context`` options."""


class BrowserLauncher(Protocol):
    """Starts and stops the browser used by the renderer."""

    async def launch(self) -> BrowserLike:
        """Start a browser; raise ``RuntimeError`` (or Playwright's error) when it cannot start."""

    async def aclose(self) -> None:
        """Stop the browser and the driver."""
