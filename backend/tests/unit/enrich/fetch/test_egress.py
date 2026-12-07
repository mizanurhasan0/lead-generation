# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""The renderer's egress proxy over loopback sockets (no browser, no internet)."""

import asyncio
import base64
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from pydantic import SecretStr

from leadatlas.domain import FetchStatus, Proxy
from leadatlas.enrich.fetch.urls import UrlRejected
from leadatlas.enrich.render.egress import EgressProxy, browser_proxy, connect_url
from leadatlas.enrich.render.hosts import HostTable
from tests.unit.enrich.fetch.helpers import PUBLIC_IP, FakeResolver
from tests.unit.enrich.fetch.loopback import LoopbackServer, mapped_connector

PORTS = frozenset({80, 443, 8080, 8443})


class Client:
    """A raw proxy client that knows the render's credentials."""

    def __init__(self, egress: EgressProxy, url: str) -> None:
        self.egress = egress
        parts = urlsplit(url)
        assert parts.port is not None
        self.port = parts.port
        token = base64.b64encode(f"{parts.username}:{parts.password}".encode()).decode()
        self.auth = f"Proxy-Authorization: Basic {token}\r\n"

    def sign(self, head: str) -> str:
        """Insert the credentials after the request line."""
        line, rest = head.split("\r\n", 1)
        return f"{line}\r\n{self.auth}{rest}"

    async def exchange(self, head: str, *, signed: bool = True, to_eof: bool = True) -> bytes:
        """Send one request; return everything until the proxy hangs up (or just the head)."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write((self.sign(head) if signed else head).encode())
        await writer.drain()
        async with asyncio.timeout(3):
            data = await (reader.read(-1) if to_eof else reader.readuntil(b"\r\n\r\n"))
        writer.close()
        return data


@pytest.fixture
async def site() -> AsyncIterator[LoopbackServer]:
    server = await LoopbackServer(lambda _path, _headers: (200, {}, b"hello")).start()
    yield server
    await server.aclose()


async def _proxy(site_port: int, attempts: list[tuple[str, int]], **kwargs: object) -> Client:
    resolver = FakeResolver(
        {"evil-cafe.com": ("10.0.0.5",), "gone-cafe.com": ()}, default=(PUBLIC_IP,)
    )
    egress = EgressProxy(
        HostTable(resolver), PORTS, connector=mapped_connector({PUBLIC_IP: site_port}, attempts),
        **kwargs,  # type: ignore[arg-type]  # upstream only
    )  # fmt: skip
    return Client(egress, await egress.start())


async def test_forwards_plain_http_in_origin_form(site: LoopbackServer) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(site.port, attempts)
    answer = await client.exchange(
        "GET http://shop.example-cafe.com:8080/menu?x=1 HTTP/1.1\r\nHost: evil-cafe.com\r\n"
        "Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\n\r\n",
    )
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 200")
    assert answer.endswith(b"hello")
    assert attempts == [(PUBLIC_IP, 8080)]
    ((method, path, headers),) = site.requests
    assert (method, path) == ("GET", "/menu?x=1")
    assert headers["connection"] == "close"
    assert headers["host"] == "shop.example-cafe.com:8080"  # from the validated URL
    assert "proxy-connection" not in headers
    assert "proxy-authorization" not in headers  # the render's credentials never leave
    assert client.egress.refusals == []


async def test_connect_tunnel_to_validated_ip(site: LoopbackServer) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(site.port, attempts)
    reader, writer = await asyncio.open_connection("127.0.0.1", client.port)
    writer.write(
        client.sign(
            "CONNECT shop.example-cafe.com:443 HTTP/1.1\r\nHost: shop.example-cafe.com:443\r\n\r\n"
        ).encode()
    )
    assert (await reader.readuntil(b"\r\n\r\n")).startswith(b"HTTP/1.1 200")
    writer.write(b"GET /tunnelled HTTP/1.1\r\nHost: x\r\n\r\n")
    assert (await reader.read(65536)).endswith(b"hello")
    writer.close()
    await client.egress.aclose()
    assert attempts == [(PUBLIC_IP, 443)]


@pytest.mark.parametrize(
    ("head", "status", "error"),
    [
        ("CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to non-public address"),
        ("CONNECT 127.0.0.1:9999 HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to port"),
        ("GET http://10.0.0.5/admin HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to non-public address"),
        ("GET http://evil-cafe.com/x HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to non-public address"),
        ("GET http://localhost:8080/ HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to host"),
        ("GET http://gone-cafe.com/ HTTP/1.1\r\n\r\n", FetchStatus.DNS_ERROR, "dns: no such host"),
        ("GET /relative HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to scheme"),
        ("GET http://shop.example-cafe.com/ws HTTP/1.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n",
         FetchStatus.UNSAFE_TARGET, "unsafe: websocket"),
        ("GET http://u:p@shop.example-cafe.com/ HTTP/1.1\r\n\r\n", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to userinfo"),
    ],
)  # fmt: skip
async def test_refuses_without_connecting(
    site: LoopbackServer, head: str, status: FetchStatus, error: str
) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(site.port, attempts)
    answer = await client.exchange(head)
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 403")
    assert b"Connection: close" in answer
    assert attempts == []
    assert [(r.status, r.error) for r in client.egress.refusals] == [(status, error)]


@pytest.mark.parametrize(
    ("target", "error"),
    [
        ("[::1]:443", "unsafe: redirect to non-public address"),
        ("[::]:443", "unsafe: redirect to non-public address"),
        ("[::ffff:127.0.0.1]:443", "unsafe: redirect to non-public address"),
        ("[::ffff:7f00:1]:443", "unsafe: redirect to non-public address"),
        ("[::127.0.0.1]:443", "unsafe: redirect to non-public address"),
        ("[64:ff9b::a00:5]:443", "unsafe: redirect to non-public address"),
        ("[2002:7f00:1::]:443", "unsafe: redirect to non-public address"),
        ("[fe80::1%25eth0]:443", "unsafe: redirect to host"),
        ("[fd00::1]:443", "unsafe: redirect to non-public address"),
        ("[::1:443", "unsafe: redirect to host"),
        ("::1:443", "unsafe: redirect to host"),
        ("0.0.0.0:443", "unsafe: redirect to non-public address"),
        ("127.1:443", "unsafe: redirect to host"),  # not dotted-quad: never a name either
        ("2130706433:443", "unsafe: redirect to host"),  # not dotted-quad: never a name either
        ("0x7f.0.0.1:443", "unsafe: redirect to host"),  # not dotted-quad: never a name either
        ("169.254.169.254:443", "unsafe: redirect to non-public address"),
        ("evil-cafe.com:443", "unsafe: redirect to non-public address"),
        ("user@shop.example-cafe.com:443", "unsafe: redirect to userinfo"),
        ("user:pw@127.0.0.1:443", "unsafe: redirect to userinfo"),
        ("shop.example-cafe.com:0", "unsafe: redirect to port"),
        ("shop.example-cafe.com:00443", "unsafe: redirect to port"),
        ("shop.example-cafe.com:65536", "unsafe: redirect to port"),
        ("shop.example-cafe.com:99999", "unsafe: redirect to port"),
        ("shop.example-cafe.com:22", "unsafe: redirect to port"),
        ("shop.example-cafe.com:6379", "unsafe: redirect to port"),
        ("shop.example-cafe.com:+443", "unsafe: redirect to host"),
        ("shop.example-cafe.com:443x", "unsafe: redirect to host"),
        ("shop.example-cafe.com", "unsafe: redirect to host"),
        ("shop.example-cafe.com:", "unsafe: redirect to host"),
        ("shop.example-cafe.com:443/x", "unsafe: redirect to host"),
        ("shop.example-cafe.com:443#x", "unsafe: redirect to host"),
        ("http://shop.example-cafe.com:443", "unsafe: redirect to host"),
        (":443", "unsafe: redirect to host"),
        ("localhost:443", "unsafe: redirect to host"),
        ("printer.local:443", "unsafe: redirect to host"),
    ],
)  # fmt: skip
async def test_connect_target_parsing_refuses(
    site: LoopbackServer, target: str, error: str
) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(site.port, attempts)
    answer = await client.exchange(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n")
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 403")
    assert attempts == []
    assert [(r.status, r.error) for r in client.egress.refusals] == [
        (FetchStatus.UNSAFE_TARGET, error)
    ]


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("SHOP.Example-Cafe.com:443", (PUBLIC_IP, 443)),
        ("shop.example-cafe.com.:8443", (PUBLIC_IP, 8443)),
        ("shop.example-cafe.com:80", (PUBLIC_IP, 80)),
        (f"{PUBLIC_IP}:443", (PUBLIC_IP, 443)),
    ],
)  # fmt: skip
async def test_connect_target_parsing_accepts(
    site: LoopbackServer, target: str, expected: tuple[str, int]
) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(site.port, attempts)
    answer = await client.exchange(f"CONNECT {target} HTTP/1.1\r\n\r\n", to_eof=False)
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 200")
    assert attempts == [expected]


def test_connect_url() -> None:
    assert connect_url("shop.example-cafe.com:443") == "https://shop.example-cafe.com:443/"
    assert connect_url("[2001:db8::1]:8443") == "https://[2001:db8::1]:8443/"
    assert connect_url("a@b:443") == UrlRejected(FetchStatus.UNSAFE_TARGET, "unsafe: userinfo")
    assert connect_url("b:0") == UrlRejected(FetchStatus.UNSAFE_TARGET, "unsafe: port")
    assert connect_url("b 443") == UrlRejected(FetchStatus.UNSAFE_TARGET, "unsafe: host")


def test_browser_proxy_option() -> None:
    assert browser_proxy("http://127.0.0.1:9") == {
        "server": "http://127.0.0.1:9",
        "bypass": "<-loopback>",
    }
    assert browser_proxy("http://a%40b:c%3Ad@[::1]:9") == {
        "server": "http://[::1]:9", "bypass": "<-loopback>", "username": "a@b", "password": "c:d",
    }  # fmt: skip


async def test_malformed_head_is_refused(site: LoopbackServer) -> None:
    client = await _proxy(site.port, [])
    assert (await client.exchange("garbage\r\n\r\n", signed=False)).startswith(b"HTTP/1.1 403")
    _reader, writer = await asyncio.open_connection("127.0.0.1", client.port)
    writer.close()  # a client that leaves without a request is harmless
    await writer.wait_closed()
    await asyncio.sleep(0.05)  # let the proxy notice the empty connection
    await client.egress.aclose()


# --- credentials: only the render's Chrome may use the listener ---------------------------


@pytest.mark.parametrize(
    "auth",
    [
        None,
        "Basic ",
        "Basic dTpw",
        "Bearer {token}",
        "Basic {token}x",
        "Basic {wrong}",
    ],
)  # fmt: skip
async def test_requires_the_render_credentials(site: LoopbackServer, auth: str | None) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(site.port, attempts)
    token = client.auth.split("Basic ", 1)[1].strip()
    wrong = base64.b64encode(b"someone:else").decode()
    heads = [
        "GET http://shop.example-cafe.com/ HTTP/1.1\r\nHost: shop.example-cafe.com\r\n",
        "CONNECT shop.example-cafe.com:443 HTTP/1.1\r\n",
    ]
    extra = (
        "" if auth is None else f"Proxy-Authorization: {auth.format(token=token, wrong=wrong)}\r\n"
    )
    for head in heads:
        answer = await client.exchange(head + extra + "\r\n", signed=False)
        assert answer.startswith(b"HTTP/1.1 407")
        assert b'Proxy-Authenticate: Basic realm="leadatlas-render"' in answer
    await client.egress.aclose()
    assert attempts == []
    assert site.connections == 0
    assert client.egress.refusals == []  # not a navigation refusal: Chrome retries with auth


async def test_credentials_are_per_render(site: LoopbackServer) -> None:
    one = await _proxy(site.port, [])
    two = await _proxy(site.port, [])
    assert one.auth != two.auth
    head = "GET http://shop.example-cafe.com/ HTTP/1.1\r\n" + one.auth + "\r\n"
    assert (await two.exchange(head, signed=False)).startswith(b"HTTP/1.1 407")
    assert (await one.exchange(head, signed=False)).startswith(b"HTTP/1.1 200")
    await one.egress.aclose()
    await two.egress.aclose()


# --- one request per plain-HTTP connection -------------------------------------------------


class KeepAliveServer:
    """An upstream that keeps connections open and records every request line and body."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, bytes]] = []
        self.port = 0
        self._server: asyncio.Server | None = None

    async def start(self) -> "KeepAliveServer":
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
                length = 0
                for line in head.split("\r\n"):
                    if line.lower().startswith("content-length:"):
                        length = int(line.split(":", 1)[1])
                body = await reader.readexactly(length) if length else b""
                self.seen.append((head.split("\r\n", 1)[0], body))
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n"
                    b"Keep-Alive: timeout=60\r\n\r\nok"
                )
                await writer.drain()
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            writer.close()

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.abort_clients()
            await self._server.wait_closed()


@pytest.fixture
async def keepalive() -> AsyncIterator[KeepAliveServer]:
    server = await KeepAliveServer().start()
    yield server
    await server.aclose()


async def _read_to_eof(reader: asyncio.StreamReader) -> bytes:
    async with asyncio.timeout(2):
        return await reader.read(-1)


async def test_later_requests_on_a_connection_are_never_forwarded(
    keepalive: KeepAliveServer,
) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(keepalive.port, attempts)
    reader, writer = await asyncio.open_connection("127.0.0.1", client.port)
    writer.write(
        client.sign(
            "GET http://shop.example-cafe.com/ HTTP/1.1\r\nHost: shop.example-cafe.com\r\n"
            "Proxy-Connection: keep-alive\r\n\r\n"
        ).encode()
    )
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    assert b"Connection: close\r\n" in head
    assert b"Proxy-Connection: close\r\n" in head
    assert b"keep-alive" not in head.lower()
    assert await reader.readexactly(2) == b"ok"
    for later in (
        "GET http://evil-cafe.com/admin HTTP/1.1\r\nHost: evil-cafe.com\r\n\r\n",
        "GET http://127.0.0.1:6379/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
    ):
        with_auth = client.sign(later).encode()
        try:
            writer.write(with_auth)
            await writer.drain()
        except OSError:
            break  # the proxy already closed the connection
    assert await _read_to_eof(reader) == b""  # no second response: the proxy hung up
    writer.close()
    await asyncio.sleep(0.05)
    await client.egress.aclose()
    assert keepalive.seen == [("GET / HTTP/1.1", b"")]
    assert attempts == [(PUBLIC_IP, 80)]


async def test_pipelined_requests_and_body_framing(keepalive: KeepAliveServer) -> None:
    client = await _proxy(keepalive.port, [])
    reader, writer = await asyncio.open_connection("127.0.0.1", client.port)
    first = client.sign(
        "POST http://shop.example-cafe.com/form HTTP/1.1\r\nHost: shop.example-cafe.com\r\n"
        "Content-Length: 5\r\n\r\n"
    )
    second = client.sign("GET http://127.0.0.1:6379/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    writer.write(first.encode() + b"a=b&c" + second.encode())  # pipelined in one write
    await writer.drain()
    answer = await _read_to_eof(reader)
    writer.close()
    await client.egress.aclose()
    assert answer.count(b"HTTP/1.1 200") == 1
    assert keepalive.seen == [("POST /form HTTP/1.1", b"a=b&c")]


@pytest.mark.parametrize(
    "framing",
    [
        "Transfer-Encoding: chunked\r\n",
        "Content-Length: 5\r\nContent-Length: 6\r\n",
        "Content-Length: -1\r\n",
        "Content-Length: 0x10\r\n",
    ],
)  # fmt: skip
async def test_unrelayable_request_framing_is_refused(
    keepalive: KeepAliveServer, framing: str
) -> None:
    attempts: list[tuple[str, int]] = []
    client = await _proxy(keepalive.port, attempts)
    head = f"POST http://shop.example-cafe.com/ HTTP/1.1\r\nHost: shop.example-cafe.com\r\n{framing}\r\n"
    answer = await client.exchange(head)
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 403")
    assert attempts == []
    assert keepalive.seen == []


async def test_interim_response_heads_are_closed_too() -> None:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 103 Early Hints\r\nLink: </a.css>\r\n\r\n"
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n\r\nok"
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    client = await _proxy(server.sockets[0].getsockname()[1], [])
    answer = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    server.close()
    await server.wait_closed()
    assert answer.count(b"\r\nConnection: close\r\n") == 2
    assert b"keep-alive" not in answer
    assert answer.endswith(b"\r\n\r\nok")


async def test_upstream_that_sends_no_response_is_a_bad_gateway() -> None:
    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    client = await _proxy(server.sockets[0].getsockname()[1], [])
    answer = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    server.close()
    await server.wait_closed()
    assert answer.startswith(b"HTTP/1.1 502")


# --- chaining through an upstream proxy ----------------------------------------------------


class Upstream:
    """A scripted upstream proxy: records each CONNECT head and when its client hung up."""

    def __init__(self, answer: bytes | None, site_port: int = 0) -> None:
        self.answer = answer
        self.site_port = site_port
        self.heads: list[str] = []
        self.hung_up = asyncio.Event()
        self.port = 0
        self._server: asyncio.Server | None = None

    async def start(self) -> "Upstream":
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self

    def proxy(self, userinfo: str = "u:p@") -> Proxy:
        url = SecretStr(f"http://{userinfo}127.0.0.1:{self.port}")
        return Proxy(url=url, scheme="http", label="up")

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            self.heads.append((await reader.readuntil(b"\r\n\r\n")).decode())
            if self.answer is not None:
                writer.write(self.answer)
                await writer.drain()
            if self.answer == b"HTTP/1.1 200 OK\r\n\r\n":
                up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.site_port)
                up_writer.write(await reader.readuntil(b"\r\n\r\n"))
                writer.write(await up_reader.read(-1))
                await writer.drain()
                up_writer.close()
            await reader.read()  # until the egress hangs up
            self.hung_up.set()
        except (asyncio.IncompleteReadError, OSError):
            self.hung_up.set()
        finally:
            writer.close()

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.abort_clients()
            await self._server.wait_closed()


async def test_upstream_proxy_chaining(site: LoopbackServer) -> None:
    upstream = await Upstream(b"HTTP/1.1 200 OK\r\n\r\n", site.port).start()
    client = await _proxy(site.port, [], upstream=upstream.proxy())
    answer = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    await upstream.aclose()
    assert answer.endswith(b"hello")
    assert upstream.heads[0].startswith(f"CONNECT {PUBLIC_IP}:80 HTTP/1.1")  # no DNS upstream
    assert "Proxy-Authorization: Basic dTpw" in upstream.heads[0]
    assert not client.egress.proxy_failed

    dead = Proxy(url=SecretStr("http://127.0.0.1:9"), scheme="http", label="dead")
    client = await _proxy(site.port, [], upstream=dead)
    answer = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 502")
    assert (client.egress.proxy_failed, client.egress.proxy_error) == (
        True,
        "proxy: connect failed",
    )


async def test_upstream_credentials_are_percent_decoded(site: LoopbackServer) -> None:
    upstream = await Upstream(b"HTTP/1.1 200 OK\r\n\r\n", site.port).start()
    proxy = upstream.proxy("us%40er:p%3As%25s@")
    client = await _proxy(site.port, [], upstream=proxy)
    answer = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    await upstream.aclose()
    assert answer.endswith(b"hello")
    token = base64.b64encode(b"us@er:p:s%s").decode()
    assert f"Proxy-Authorization: Basic {token}\r\n" in upstream.heads[0]


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic\r\n\r\n", "proxy: auth required"),
        (b"HTTP/1.1 403 Forbidden\r\n\r\n", "proxy: connect failed"),
        (b"HTTP/1.1 200 OK\r\nX-Pad: " + b"a" * 70_000 + b"\r\n\r\n", "proxy: connect failed"),
        (b"HTTP/1.1 200 OK\r\n", "proxy: connect failed"),  # then nothing: timeout
    ],
)  # fmt: skip
async def test_upstream_failures_close_the_upstream_socket(
    site: LoopbackServer, monkeypatch: pytest.MonkeyPatch, answer: bytes, error: str
) -> None:
    monkeypatch.setattr("leadatlas.enrich.render.egress.CONNECT_TIMEOUT_S", 0.3)
    upstream = await Upstream(answer).start()
    client = await _proxy(site.port, [], upstream=upstream.proxy())
    reply = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    async with asyncio.timeout(1):  # the egress hung up on the upstream, not left it open
        await upstream.hung_up.wait()
    await client.egress.aclose()
    await upstream.aclose()
    assert reply.startswith(b"HTTP/1.1 502")
    assert (client.egress.proxy_failed, client.egress.proxy_error) == (True, error)
    assert site.connections == 0


async def test_response_framing_ends_the_exchange(keepalive: KeepAliveServer) -> None:
    client = await _proxy(keepalive.port, [])
    answer = await client.exchange("HEAD http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    assert answer.startswith(b"HTTP/1.1 200")
    assert answer.endswith(b"\r\n\r\n")  # a HEAD response has no body, whatever its length

    async def chunked(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\r\n0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(chunked, "127.0.0.1", 0)
    client = await _proxy(server.sockets[0].getsockname()[1], [])
    answer = await client.exchange("GET http://shop.example-cafe.com/ HTTP/1.1\r\n\r\n")
    await client.egress.aclose()
    server.close()
    await server.wait_closed()
    assert answer.endswith(b"2\r\nok\r\n0\r\n\r\n")  # relayed until the upstream closed
