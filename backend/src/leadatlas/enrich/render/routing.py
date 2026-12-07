"""Request routing for one render call (04-enrich.md section 3, "Request routing")."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from leadatlas.domain import FetchStatus
from leadatlas.enrich.fetch.netguard import ResolveFailed
from leadatlas.enrich.fetch.urls import UrlRejected, normalise_url
from leadatlas.enrich.render.browser import RequestLike, RouteLike, WebSocketRouteLike
from leadatlas.enrich.render.hosts import HostTable

ABORTED_TYPES = frozenset({
    "image", "media", "font", "stylesheet", "websocket", "manifest", "texttrack",
    "eventsource", "ping", "other",
})  # fmt: skip
CHECKED_TYPES = frozenset({"document", "script", "xhr", "fetch"})
POST_CHECKED_TYPES = CHECKED_TYPES

Forward = Callable[[RouteLike, RequestLike], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why a browser request was aborted, as the result it gives for a main navigation."""

    status: FetchStatus
    error: str


async def continue_route(route: RouteLike, _request: RequestLike) -> None:
    """Send an allowed request to the network (the production ``Forward``)."""
    await route.continue_()


class RequestGuard:
    """Aborts every request the renderer does not need or may not make.

    Host checks (URL rules and the public-address rule) come from the render's ``HostTable``.
    Routing is the first layer only: Chrome's own redirects and WebSockets bypass it, and the
    egress proxy (``egress.py``) enforces the same rules on every connection.
    """

    def __init__(
        self,
        hosts: HostTable,
        allowed_ports: frozenset[int],
        forward: Forward = continue_route,
    ) -> None:
        self._hosts = hosts
        self._ports = allowed_ports
        self._forward = forward
        self.blocked_navigation: Refusal | None = None
        self.aborted: list[tuple[str, str]] = []

    async def handle(self, route: RouteLike, request: RequestLike) -> None:
        """Route handler for ``context.route("**/*", ...)``."""
        kind = request.resource_type
        if kind not in CHECKED_TYPES:
            self.aborted.append((kind, request.url))
            await route.abort()
            return
        refusal = await self.check(request.url)
        if refusal is not None:
            self.aborted.append((kind, request.url))
            is_navigation = kind == "document" and request.is_navigation_request()
            if is_navigation and self.blocked_navigation is None:
                self.blocked_navigation = refusal
            await route.abort()
            return
        await self._forward(route, request)

    async def check(self, url: str) -> Refusal | None:
        """Return why ``url`` may not be requested, or ``None`` when it may."""
        parsed = normalise_url(url, self._ports)
        if isinstance(parsed, UrlRejected):
            return Refusal(FetchStatus.UNSAFE_TARGET, f"unsafe: redirect to {parsed.reason}")
        outcome = await self._hosts.lookup(parsed.host, is_ip=parsed.is_ip)
        if isinstance(outcome, ResolveFailed):
            return Refusal(outcome.status, outcome.error)
        return None


async def block_web_socket(route: WebSocketRouteLike) -> None:
    """Handler for ``context.route_web_socket``: a website render never needs a WebSocket."""
    await route.close()
