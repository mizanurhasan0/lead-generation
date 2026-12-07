# ruff: noqa: ARG002, ASYNC109 - fakes mirror Playwright and httpcore signatures; fakes mirror real signatures
"""Proxied requests never let the proxy resolve a name (04-enrich.md section 1.3).

The real httpx/httpcore proxy code runs against an in-memory network backend, so the bytes the
proxy would receive and the TLS server name are observed without opening a socket.
"""

import ssl
from collections import deque
from collections.abc import Iterable
from typing import Any

import httpcore
import httpx
from pydantic import SecretStr

from leadatlas.domain import FetchStatus, Proxy, Settings
from tests.fakes import FakeProxyPool
from tests.unit.enrich.fetch.helpers import PUBLIC_IP, FakeResolver, Harness

OK_PAGE = (
    b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 27\r\n\r\n"
    b"<html><body>hi</body></html>"
)[:-1]


class FakeStream(httpcore.AsyncNetworkStream):
    """Replays scripted reads and records writes and TLS upgrades."""

    def __init__(self, backend: "FakeBackend") -> None:
        self._backend = backend

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._backend.reads.popleft() if self._backend.reads else b""

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._backend.written.append(buffer)

    async def aclose(self) -> None:
        return None

    async def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self._backend.tls_names.append(server_hostname)
        self._backend.tls_verify.append(ssl_context.verify_mode)
        return self

    def get_extra_info(self, info: str) -> Any:
        return None


class FakeBackend(httpcore.AsyncNetworkBackend):
    """Records every TCP connect and serves scripted bytes."""

    def __init__(self, reads: Iterable[bytes]) -> None:
        self.reads: deque[bytes] = deque(reads)
        self.connects: list[tuple[str, int]] = []
        self.written: list[bytes] = []
        self.tls_names: list[str | None] = []
        self.tls_verify: list[ssl.VerifyMode] = []

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self.connects.append((host, port))
        return FakeStream(self)

    async def sleep(self, seconds: float) -> None:
        return None


def _proxied_harness(backend: FakeBackend) -> tuple[Harness, FakeProxyPool]:
    proxy = Proxy(url=SecretStr("http://user:pw@proxy.corp.net:3128"), scheme="http", label="p1")
    pool = FakeProxyPool([proxy])
    transport = httpx.AsyncHTTPTransport(proxy="http://user:pw@proxy.corp.net:3128", verify=True)
    # Test seam: run the real proxy pool over the in-memory backend.
    transport._pool._network_backend = backend  # private httpcore attribute, test only
    harness = Harness(
        lambda _r: httpx.Response(500),
        resolver=FakeResolver({}, default=(PUBLIC_IP,)),
        settings=Settings(site_fetch_use_proxy=True),
        proxies=pool,
        transport=transport,
    )
    return harness, pool


async def test_proxy_gets_ip_literal() -> None:
    backend = FakeBackend([OK_PAGE + b">"])
    harness, pool = _proxied_harness(backend)
    result = await harness.fetcher.fetch(
        "http://shop.example-cafe.com/menu", timeout_s=5, max_bytes=10_000
    )
    await harness.fetcher.aclose()
    assert result.status is FetchStatus.HTTP
    assert backend.connects == [("proxy.corp.net", 3128)]
    request_head = b"".join(backend.written)
    assert request_head.startswith(f"GET http://{PUBLIC_IP}/menu HTTP/1.1".encode())
    assert b"Host: shop.example-cafe.com" in request_head
    assert b"shop.example-cafe.com" not in request_head.split(b"\r\n", 1)[0]
    assert pool.reports and all(ok for _p, ok in pool.reports)


async def test_tunnel_tls_server_name_is_the_ip_in_httpcore() -> None:
    """Documents why proxied HTTPS fails closed: httpcore names the IP in the TLS handshake."""
    backend = FakeBackend([b"HTTP/1.1 200 Connection established\r\n\r\n", OK_PAGE + b">"])
    transport = httpx.AsyncHTTPTransport(proxy="http://proxy.corp.net:3128", verify=True)
    transport._pool._network_backend = backend  # test only
    async with httpx.AsyncClient(transport=transport) as client:
        request = client.build_request(
            "GET", f"https://{PUBLIC_IP}/", extensions={"sni_hostname": "shop.example-cafe.com"}
        )
        await client.send(request)
    assert backend.written[0].split(b"\r\n", 1)[0] == f"CONNECT {PUBLIC_IP}:443 HTTP/1.1".encode()
    assert backend.tls_names == [PUBLIC_IP]


async def test_proxy_tunnel_tls_uses_hostname() -> None:
    """Proxied HTTPS fails closed with ``ssl:``: no TLS is ever verified against the IP."""
    backend = FakeBackend([b"HTTP/1.1 200 Connection established\r\n\r\n", OK_PAGE + b">"])
    harness, pool = _proxied_harness(backend)
    result = await harness.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=10_000
    )
    await harness.fetcher.aclose()
    assert (result.status, result.error) == (
        FetchStatus.SSL_ERROR,
        "ssl: proxy tunnel cannot verify hostname",
    )
    assert backend.connects == []
    assert backend.tls_names == []
    assert harness.records() == 0
    assert pool.reports == []


async def test_proxy_refusal_is_reported_not_recorded() -> None:
    proxy = Proxy(url=SecretStr("http://proxy.corp.net:3128"), scheme="http", label="p1")
    pool = FakeProxyPool([proxy])

    def refuse(_request: httpx.Request) -> httpx.Response:
        raise httpx.ProxyError("407 Proxy Authentication Required")

    harness = Harness(refuse, settings=Settings(site_fetch_use_proxy=True), proxies=pool)
    result = await harness.fetcher.fetch(
        "http://shop.example-cafe.com/", timeout_s=5, max_bytes=100
    )
    assert (result.status, result.error) == (FetchStatus.ERROR, "proxy: auth required")
    assert harness.records() == 0
    assert pool.reports == [(proxy, False)]

    def unreachable(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    harness = Harness(unreachable, settings=Settings(site_fetch_use_proxy=True), proxies=pool)
    result = await harness.fetcher.fetch(
        "http://shop.example-cafe.com/", timeout_s=5, max_bytes=100
    )
    assert result.error == "proxy: connect failed"
    assert len(harness.requests) == 1


async def test_proxy_unused_when_setting_off() -> None:
    proxy = Proxy(url=SecretStr("http://proxy.corp.net:3128"), scheme="http", label="p1")
    pool = FakeProxyPool([proxy])
    harness = Harness(lambda _r: httpx.Response(204), proxies=pool)
    await harness.fetcher.fetch("https://shop.example-cafe.com/", timeout_s=5, max_bytes=100)
    assert pool.acquired == []
