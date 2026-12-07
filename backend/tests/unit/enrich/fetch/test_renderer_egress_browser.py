# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""Real Chrome cannot reach a private address by any of the five bypass vectors.

The "site" and the "internal" service are loopback servers. The egress proxy's connector maps
the site's validated public IP to the site server; every other connection attempt is recorded
and refused. Requests are not fulfilled by routing here: Chrome really follows redirects and
opens WebSockets itself, which is exactly what the egress proxy must contain. Marked
``browser``; nothing leaves 127.0.0.1.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import pytest

from leadatlas.domain import FetchStatus, Proxy, Settings
from leadatlas.enrich.render.egress import EgressLike, EgressProxy
from leadatlas.enrich.render.hosts import HostTable
from leadatlas.enrich.render.renderer import PlaywrightPageRenderer
from tests.fakes import FakeCircuitBreaker, FakeClock, FakeRateLimiter
from tests.unit.enrich.fetch.helpers import PUBLIC_IP, FakeResolver
from tests.unit.enrich.fetch.loopback import LoopbackServer, Reply, mapped_connector

pytestmark = pytest.mark.browser

SITE = "http://shop.example-cafe.com:8080"
TEXT = "<p>" + "Fresh bread and coffee every morning in Austin. " * 10 + "</p>"
VECTORS = {
    "websocket": "<script>try { new WebSocket('ws://127.0.0.1:{P}/ws'); } catch (e) {}</script>",
    "script": "<script src='/redirect/script'></script>",
    "fetch": "<script>fetch('/redirect/fetch').catch(() => 0);</script>",
    "xhr": "<script>var x = new XMLHttpRequest(); x.open('GET', '/redirect/xhr'); x.send();</script>",
    "iframe": "<iframe src='/redirect/frame'></iframe>",
}


@dataclass
class World:
    vector: str
    site: LoopbackServer
    internal: LoopbackServer
    attempts: list[tuple[str, int]]
    egresses: list[EgressProxy]
    renderer: PlaywrightPageRenderer


def _site_router(internal_port: int, vector: str) -> Callable[[str, dict[str, str]], Reply]:
    def route(path: str, _headers: dict[str, str]) -> Reply:
        if path.startswith("/redirect/"):
            return 302, {"Location": f"http://127.0.0.1:{internal_port}/internal{path}"}, b""
        page = VECTORS[vector].replace("{P}", str(internal_port))
        body = f"<html><body><h1>Cafe</h1>{TEXT}{page}</body></html>".encode()
        return 200, {"Content-Type": "text/html"}, body

    return route


@pytest.fixture
async def world(request: pytest.FixtureRequest) -> AsyncIterator[World]:
    internal = await LoopbackServer(
        lambda _p, _h: (200, {"Access-Control-Allow-Origin": "*"}, b"secret")
    ).start()
    site = await LoopbackServer(_site_router(internal.port, request.param)).start()
    attempts: list[tuple[str, int]] = []
    egresses: list[EgressProxy] = []

    def egress(hosts: HostTable, upstream: Proxy | None) -> EgressLike:
        made = EgressProxy(
            hosts, Settings().fetch_allowed_ports, upstream=upstream,
            connector=mapped_connector({PUBLIC_IP: site.port}, attempts),
        )  # fmt: skip
        egresses.append(made)
        return made

    renderer = PlaywrightPageRenderer(
        Settings(), FakeRateLimiter(), FakeCircuitBreaker(), FakeClock(),
        resolver=FakeResolver({}, default=(PUBLIC_IP,)), egress=egress,
    )  # fmt: skip
    yield World(request.param, site, internal, attempts, egresses, renderer)
    await renderer.aclose()
    await site.aclose()
    await internal.aclose()


@pytest.mark.parametrize("world", list(VECTORS), indirect=True)
async def test_bypass_vectors_never_reach_private_addresses(world: World) -> None:
    result = await world.renderer.render(SITE + "/", timeout_s=15)
    assert result.status is FetchStatus.RENDERED, result.error
    assert world.internal.connections == 0  # nothing reached the internal service
    assert all(address == PUBLIC_IP for address, _port in world.attempts)
    assert world.site.requests[0][1] == "/"
    if (
        world.vector != "websocket"
    ):  # Chrome really followed the redirect, and the egress refused it
        assert any(path.startswith("/redirect/") for _m, path, _h in world.site.requests)
        assert any("127.0.0.1" in r.url for r in world.egresses[0].refusals)


@pytest.mark.parametrize("world", ["script"], indirect=True)
async def test_main_navigation_redirect_to_private_is_unsafe(world: World) -> None:
    result = await world.renderer.render(SITE + "/redirect/main", timeout_s=15)
    assert result.status is FetchStatus.UNSAFE_TARGET
    assert result.html is None
    assert world.internal.connections == 0
    assert world.egresses[0].refusals


class ProbedEgress(EgressProxy):
    """An egress that, once listening, is tried by a local client without the credentials."""

    probe = b""

    async def start(self) -> str:
        url = await super().start()
        assert self.address is not None
        reader, writer = await asyncio.open_connection(*self.address)
        writer.write(f"GET {SITE}/ HTTP/1.1\r\nHost: shop.example-cafe.com:8080\r\n\r\n".encode())
        self.probe = await reader.read(-1)
        writer.close()
        return url


async def test_only_the_render_chrome_can_use_its_egress() -> None:
    site = await LoopbackServer(_site_router(9, "script")).start()
    attempts: list[tuple[str, int]] = []
    egresses: list[ProbedEgress] = []

    def egress(hosts: HostTable, upstream: Proxy | None) -> EgressLike:
        made = ProbedEgress(
            hosts, Settings().fetch_allowed_ports, upstream=upstream,
            connector=mapped_connector({PUBLIC_IP: site.port}, attempts),
        )  # fmt: skip
        egresses.append(made)
        return made

    renderer = PlaywrightPageRenderer(
        Settings(), FakeRateLimiter(), FakeCircuitBreaker(), FakeClock(),
        resolver=FakeResolver({}, default=(PUBLIC_IP,)), egress=egress,
    )  # fmt: skip
    try:
        result = await renderer.render(SITE + "/", timeout_s=15)
    finally:
        await renderer.aclose()
        await site.aclose()
    assert egresses[0].probe.startswith(b"HTTP/1.1 407")  # the local client was refused
    assert result.status is FetchStatus.RENDERED, result.error  # Chrome authenticated
    assert site.requests[0][1] == "/"
    assert "proxy-authorization" not in site.requests[0][2]


async def test_chrome_cannot_reuse_a_validated_connection_for_another_host() -> None:
    """A keep-alive site: Chrome must not send a later request for another host down the
    plain-HTTP connection the egress validated for this one."""
    seen: list[bytes] = []
    later = (
        "function ready() { document.getElementById('t').textContent = '" + TEXT + "'; }"
        "fetch('/again').then(function (r) { return r.text(); })"
        ".then(function () { return fetch('http://other-cafe.com:8080/x', {mode: 'no-cors'}); })"
        ".then(ready, ready);"
    )
    page = f"<html><body><h1>Cafe</h1><p id='t'></p><script>{later}</script></body></html>".encode()

    async def keep_alive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                seen.append((await reader.readuntil(b"\r\n\r\n")).split(b"\r\n", 1)[0])
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: keep-alive\r\n"
                    b"Content-Length: %d\r\n\r\n" % len(page) + page
                )
                await writer.drain()
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(keep_alive, "127.0.0.1", 0)
    attempts: list[tuple[str, int]] = []
    egresses: list[EgressProxy] = []

    def egress(hosts: HostTable, upstream: Proxy | None) -> EgressLike:
        made = EgressProxy(
            hosts, Settings().fetch_allowed_ports, upstream=upstream,
            connector=mapped_connector({PUBLIC_IP: server.sockets[0].getsockname()[1]}, attempts),
        )  # fmt: skip
        egresses.append(made)
        return made

    resolver = FakeResolver(
        {"other-cafe.com": ("8.8.4.4",), "gone-cafe.com": ()}, default=(PUBLIC_IP,)
    )
    renderer = PlaywrightPageRenderer(
        Settings(), FakeRateLimiter(), FakeCircuitBreaker(), FakeClock(),
        resolver=resolver, egress=egress,
    )  # fmt: skip
    try:
        result = await renderer.render(SITE + "/", timeout_s=15)
    finally:
        await renderer.aclose()
        server.close()
        server.abort_clients()
        await server.wait_closed()
    assert result.status is FetchStatus.RENDERED, result.error
    assert result.html is not None
    assert "Fresh bread" in result.html  # both fetches finished before the render ended
    assert seen == [b"GET / HTTP/1.1", b"GET /again HTTP/1.1"]  # nothing else reached it
    assert ("8.8.4.4", 8080) in attempts  # other-cafe.com got its own validated connection
