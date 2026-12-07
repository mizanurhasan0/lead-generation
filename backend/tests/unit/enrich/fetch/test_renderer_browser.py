"""The renderer in real headless Chrome; every request is fulfilled from fixtures (no network).

Marked ``browser``: run with ``make test-browser``.
"""

from collections.abc import AsyncIterator
from typing import cast

import pytest
from playwright.async_api import Route

from leadatlas.domain import FetchStatus, Proxy, Settings
from leadatlas.enrich.render.browser import RequestLike, RouteLike
from leadatlas.enrich.render.egress import EgressLike, EgressProxy
from leadatlas.enrich.render.hosts import HostTable
from leadatlas.enrich.render.renderer import PlaywrightPageRenderer
from tests.fakes import FakeCircuitBreaker, FakeClock, FakeRateLimiter
from tests.unit.enrich.fetch.helpers import PUBLIC_IP, FakeResolver, fixture_text
from tests.unit.enrich.fetch.loopback import mapped_connector

pytestmark = pytest.mark.browser

ORIGIN = "https://shop.example-cafe.com"
APP_JS = """
document.getElementById('root').innerHTML =
  '<main><h1>Orbit Coworking</h1><p>' + 'Hot desks and private offices in Austin. '.repeat(12) +
  '</p><a href="mailto:hello@orbitcowork.com">hello@orbitcowork.com</a></main>';
"""
SITE: dict[str, tuple[int, str, str, dict[str, str]]] = {
    "/": (
        200,
        "text/html",
        fixture_text("csr_shell/home.html").replace(
            '<script type="module" src="/assets/index-4f2a.js"></script>',
            '<script src="/assets/app.js" defer></script><link rel="stylesheet" href="/s.css">',
        )
        + '<img src="/logo.png">',
        {},
    ),
    "/assets/app.js": (200, "application/javascript", APP_JS, {}),
    "/wall": (403, "text/html", fixture_text("wall_cloudflare.html"), {}),
    "/sneaky": (
        200,
        "text/html",
        (
            "<html><body><p>Sneaky page</p><iframe src='http://192.168.1.1/'></iframe>"
            "<script>fetch('http://10.0.0.5/x').catch(() => 0);"
            "fetch('https://shop.example-cafe.com/api').catch(() => 0);</script></body></html>"
        ),
        {},
    ),
    "/file.pdf": (200, "application/pdf", "%PDF-1.4", {}),
}


class FixtureServer:
    """Fulfils allowed requests from ``SITE`` and records what reached it."""

    def __init__(self) -> None:
        self.served: list[str] = []

    async def __call__(self, route: RouteLike, request: RequestLike) -> None:
        path = request.url.removeprefix(ORIGIN)
        self.served.append(path)
        status, ctype, body, headers = SITE.get(path, (404, "text/html", "not found", {}))
        await cast("Route", route).fulfill(
            status=status, headers={"content-type": ctype, **headers}, body=body
        )


def _no_network_egress(hosts: HostTable, _upstream: Proxy | None) -> EgressLike:
    # Routed requests are fulfilled from fixtures; anything else must not leave the machine.
    return EgressProxy(hosts, Settings().fetch_allowed_ports, connector=mapped_connector({}, []))


@pytest.fixture
async def rig() -> AsyncIterator[tuple[PlaywrightPageRenderer, FixtureServer]]:
    server = FixtureServer()
    renderer = PlaywrightPageRenderer(
        Settings(),
        FakeRateLimiter(),
        FakeCircuitBreaker(),
        FakeClock(),
        resolver=FakeResolver({}, default=(PUBLIC_IP,)),
        forward=server,
        egress=_no_network_egress,
    )
    yield renderer, server
    await renderer.aclose()


async def test_renders_client_side_page(rig: tuple[PlaywrightPageRenderer, FixtureServer]) -> None:
    renderer, server = rig
    result = await renderer.render(ORIGIN + "/", timeout_s=20)
    assert result.status is FetchStatus.RENDERED, result.error
    assert result.html is not None
    assert "hello@orbitcowork.com" in result.html
    assert result.final_url == ORIGIN + "/"
    # images and stylesheets never reach the network; the document and script do
    assert server.served == ["/", "/assets/app.js"]


async def test_wall_returns_blocked(rig: tuple[PlaywrightPageRenderer, FixtureServer]) -> None:
    renderer, _server = rig
    result = await renderer.render(ORIGIN + "/wall", timeout_s=20)
    assert (result.status, result.error) == (FetchStatus.BLOCKED, "blocked: cloudflare challenge")


async def test_private_subrequests_never_reach_the_network(
    rig: tuple[PlaywrightPageRenderer, FixtureServer],
) -> None:
    renderer, server = rig
    result = await renderer.render(ORIGIN + "/sneaky", timeout_s=20)
    assert result.status is FetchStatus.RENDERED
    assert sorted(server.served) == ["/api", "/sneaky"]


async def test_non_html_main_response(rig: tuple[PlaywrightPageRenderer, FixtureServer]) -> None:
    renderer, _server = rig
    result = await renderer.render(ORIGIN + "/file.pdf", timeout_s=20)
    assert result.status is FetchStatus.NON_HTML
