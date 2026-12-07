# ruff: noqa: ARG002, ASYNC109 - fakes mirror Playwright and httpcore signatures; fakes mirror real signatures
"""Recording fakes for the renderer's browser Protocols (no Chrome needed)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from re import Pattern
from typing import Any

from leadatlas.enrich.render.browser import (
    BrowserLike,
    ContextLike,
    PageLike,
    RemoteAddr,
    RequestLike,
    ResponseLike,
    RouteHandler,
    WebSocketHandler,
)


@dataclass
class FakeRequest:
    """A request with a resource type."""

    url: str
    resource_type: str
    navigation: bool = False

    def is_navigation_request(self) -> bool:
        return self.navigation


@dataclass
class FakeRoute:
    """Records whether the request was aborted or continued."""

    request: FakeRequest
    outcome: str | None = None

    async def abort(self, error_code: str | None = None) -> None:
        self.outcome = "abort"

    async def continue_(self) -> None:
        self.outcome = "continue"


@dataclass
class FakeResponse:
    """A response with headers and an optional peer address."""

    status: int = 200
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "text/html"})
    ip: str | None = "93.184.216.34"
    request: RequestLike = field(default_factory=lambda: FakeRequest("https://x/", "document"))

    async def all_headers(self) -> dict[str, str]:
        return dict(self.headers)

    async def server_addr(self) -> RemoteAddr | None:
        return None if self.ip is None else {"ipAddress": self.ip, "port": 443}


@dataclass
class FakeDialog:
    dismissed: bool = False

    async def dismiss(self) -> None:
        self.dismissed = True


class FakePage:
    """Scripted page; any attribute outside ``PageLike`` is recorded as a forbidden call."""

    def __init__(self, context: "FakeContext", script: "PageScript") -> None:
        self._context = context
        self._script = script
        self.handlers: dict[str, list[Callable[..., Any]]] = {}
        self.calls: list[str] = []
        self.forbidden: list[str] = []
        self.url = script.final_url
        self._contents = list(script.contents)

    def __getattr__(self, name: str) -> Any:
        self.forbidden.append(name)
        msg = f"renderer called {name}"
        raise AssertionError(msg)

    def on(self, event: str, f: Callable[..., Any]) -> None:
        self.handlers.setdefault(event, []).append(f)

    async def goto(self, url: str, *, timeout: float, wait_until: str) -> ResponseLike | None:
        self.calls.append(f"goto {url} {wait_until} {timeout}")
        for request in self._script.subrequests:
            route = FakeRoute(request)
            assert self._context.handler is not None
            await self._context.handler(route, request)
            self._context.routes.append(route)
        for response in self._script.events:
            for handler in self.handlers.get("response", []):
                handler(response)
        for handler in self.handlers.get("dialog", []):
            await handler(self._script.dialog)
        if self._script.download:
            for handler in self.handlers.get("download", []):
                handler(object())
        if self._script.goto_error is not None:
            raise self._script.goto_error
        return self._script.response

    async def content(self) -> str:
        self.calls.append("content")
        return self._contents.pop(0) if len(self._contents) > 1 else self._contents[0]

    async def wait_for_load_state(self, state: str, *, timeout: float) -> None:
        self.calls.append(f"load_state {state} {timeout}")
        if self._script.idle_error is not None:
            raise self._script.idle_error

    async def wait_for_function(self, expression: str, *, timeout: float) -> object:
        self.calls.append(f"function {timeout}")
        if self._script.settle_error is not None:
            raise self._script.settle_error
        return True


@dataclass
class PageScript:
    """What the fake page does during ``goto``."""

    contents: list[str] = field(default_factory=lambda: ["<html><body>ok</body></html>"])
    response: FakeResponse | None = field(default_factory=FakeResponse)
    final_url: str = "https://shop.example-cafe.com/"
    subrequests: list[FakeRequest] = field(default_factory=list)
    events: list[FakeResponse] = field(default_factory=list)
    dialog: FakeDialog = field(default_factory=FakeDialog)
    download: bool = False
    goto_error: BaseException | None = None
    idle_error: BaseException | None = None
    settle_error: BaseException | None = None


class FakeContext:
    """Records its options and route handler; closing is recorded."""

    def __init__(self, script: PageScript, options: dict[str, Any]) -> None:
        self.script = script
        self.options = options
        self.handler: RouteHandler | None = None
        self.routes: list[FakeRoute] = []
        self.closed = False
        self.page: FakePage | None = None
        self.ws_blocked = False

    async def route_web_socket(self, url: Pattern[str], handler: WebSocketHandler) -> None:
        assert url.pattern == ".*"
        ws = FakeWebSocket()
        await handler(ws)
        self.ws_blocked = ws.closed

    async def route(self, url: str, handler: RouteHandler) -> None:
        assert url == "**/*"
        self.handler = handler

    async def new_page(self) -> PageLike:
        self.page = FakePage(self, self.script)
        return self.page

    async def close(self) -> None:
        self.closed = True


class FakeWebSocket:
    """Records whether the handler closed it."""

    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class FakeEgress:
    """An egress proxy that never listens; ``script`` presets refusals or an upstream failure."""

    def __init__(self, hosts: object, upstream: object, script: dict[str, Any] | None) -> None:
        self.hosts = hosts
        self.upstream = upstream
        script = script or {}
        self.refusals: list[Any] = list(script.get("refusals", []))
        self.proxy_failed: bool = bool(script.get("proxy_failed", False))
        self.address: tuple[str, int] | None = ("127.0.0.1", 443)  # FakeResponse peers use 443
        self.closed = False

    async def start(self) -> str:
        return "http://127.0.0.1:9"

    async def aclose(self) -> None:
        self.closed = True


class FakeBrowser:
    """Creates a ``FakeContext`` per call with the next script."""

    def __init__(self, scripts: list[PageScript]) -> None:
        self._scripts = scripts
        self.contexts: list[FakeContext] = []
        self.connected = True

    def is_connected(self) -> bool:
        return self.connected

    async def new_context(self, **options: Any) -> ContextLike:
        script = self._scripts.pop(0) if len(self._scripts) > 1 else self._scripts[0]
        context = FakeContext(script, options)
        self.contexts.append(context)
        return context


class FakeLauncher:
    """Hands out browsers; ``fail`` makes launching raise."""

    def __init__(self, browsers: list[FakeBrowser], *, fail: bool = False) -> None:
        self._browsers = browsers
        self.launches = 0
        self.closed = False
        self._fail = fail

    async def launch(self) -> BrowserLike:
        self.launches += 1
        if self._fail:
            msg = "chrome not installed"
            raise RuntimeError(msg)
        return self._browsers.pop(0)

    async def aclose(self) -> None:
        self.closed = True
