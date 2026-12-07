"""The renderer's egress proxy: every connection Chrome makes is validated and pinned here.

Playwright routing does not see WebSockets or the requests Chrome makes when it follows a
redirect itself, so routing alone cannot keep the browser off private addresses. Each render
therefore gets its own loopback HTTP proxy (``CONNECT`` for TLS, absolute-form for plain HTTP)
that only Chrome can use: it demands the render's random credentials (``407`` otherwise). For
every connection it applies the fetcher's URL rules and the public-address rule through the
render's shared ``HostTable`` and connects only to a validated IP, so DNS is resolved once by us
and never by Chrome. A plain-HTTP connection carries exactly one request and one response
(``Connection: close`` both ways); bytes the client sends after the first request are never
forwarded. Plain-HTTP WebSocket upgrades are refused; ``wss`` is blocked by
``context.route_web_socket``. The post-hoc ``server_addr`` check stays as a second layer.
"""

import asyncio
import base64
import contextlib
import hmac
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import unquote, urlsplit

import structlog

from leadatlas.domain import FetchStatus, Proxy
from leadatlas.enrich.fetch.netguard import ResolveFailed
from leadatlas.enrich.fetch.urls import UrlRejected, normalise_url
from leadatlas.enrich.render.hosts import HostTable

log = structlog.get_logger(__name__)

Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]
Connector = Callable[[str, int], Awaitable[Streams]]

HEAD_LIMIT = 32 * 1024
UPSTREAM_HEAD_LIMIT = 64 * 1024
HEAD_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 5.0
MAX_ADDRESS_ATTEMPTS = 3
MAX_PORT = 65_535
CHUNK = 64 * 1024
CONNECT_FAILED = "proxy: connect failed"
AUTH_REQUIRED = "proxy: auth required"
_CLOSE = b"Content-Length: 0\r\nConnection: close\r\nProxy-Connection: close\r\n\r\n"
_REFUSED = b"HTTP/1.1 403 Forbidden\r\n" + _CLOSE
_BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\n" + _CLOSE
_NEEDS_AUTH = (
    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
    b'Proxy-Authenticate: Basic realm="leadatlas-render"\r\n' + _CLOSE
)
_ESTABLISHED = b"HTTP/1.1 200 Connection Established\r\n\r\n"
# Hop-by-hop headers (RFC 9110 7.6.1) plus Host, which is rewritten from the validated URL.
_HOP_HEADERS = frozenset({
    "proxy-connection", "proxy-authorization", "proxy-authenticate", "connection", "keep-alive",
    "te", "trailer", "upgrade", "host",
})  # fmt: skip
# Authority form of a CONNECT target: "host:port" or "[v6]:port", nothing else.
_AUTHORITY = re.compile(r"(\[[0-9A-Za-z:.%]+\]|[^\[\]/?#@:\s]+):([0-9]{1,5})")
_INFORMATIONAL = re.compile(rb"HTTP/1\.[01] 1(?!01)[0-9][0-9]\b")  # 101: Upgrade is dropped


async def open_tcp(address: str, port: int) -> Streams:
    """Production ``Connector``: a TCP connection to an already validated IP."""
    return await asyncio.open_connection(address, port, limit=UPSTREAM_HEAD_LIMIT)


@dataclass(frozen=True, slots=True)
class EgressRefusal:
    """A connection the proxy refused, with the result it maps to for a main navigation."""

    url: str
    status: FetchStatus
    error: str


class EgressLike(Protocol):
    """What the renderer needs from an egress proxy (tests substitute a fake)."""

    refusals: list[EgressRefusal]
    proxy_failed: bool
    proxy_error: str
    address: tuple[str, int] | None

    async def start(self) -> str:
        """Start listening; return the proxy URL, with its credentials as userinfo if any."""

    async def aclose(self) -> None:
        """Stop and drop every connection."""


EgressFactory = Callable[[HostTable, Proxy | None], EgressLike]


def browser_proxy(proxy_url: str) -> dict[str, str]:
    """Return Playwright's ``proxy`` option for ``proxy_url`` (userinfo becomes credentials).

    ``"<-loopback>"`` removes Chrome's implicit proxy bypass for localhost and 127.0.0.1.
    """
    parts = urlsplit(proxy_url)
    host = f"[{parts.hostname}]" if parts.hostname and ":" in parts.hostname else parts.hostname
    option = {"server": f"{parts.scheme}://{host}:{parts.port}", "bypass": "<-loopback>"}
    if parts.username is not None:
        option["username"] = unquote(parts.username)
        option["password"] = unquote(parts.password or "")
    return option


@dataclass(slots=True)
class _Request:
    method: str
    target: str
    version: str
    headers: list[tuple[str, str]] = field(default_factory=list)

    def values(self, name: str) -> list[str]:
        return [v for k, v in self.headers if k.lower() == name]


class _UpstreamError(Exception):
    """The upstream proxy did not open the tunnel; ``error`` is the result text."""

    def __init__(self, error: str) -> None:
        super().__init__(error)
        self.error = error


def _parse_head(head: bytes) -> _Request | None:
    lines = head.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:  # noqa: PLR2004 - method, target, version
        return None
    request = _Request(parts[0], parts[1], parts[2])
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            request.headers.append((name.strip(), value.strip()))
    return request


def connect_url(target: str) -> str | UrlRejected:
    """Return ``https://host:port/`` for an authority-form ``CONNECT`` target, or why not.

    The result still has to pass ``normalise_url``; this only rejects what is not a bare
    ``host:port`` (userinfo, paths, a missing or out-of-range port, stray brackets).
    """
    if "@" in target:
        return UrlRejected(FetchStatus.UNSAFE_TARGET, "unsafe: userinfo")
    match = _AUTHORITY.fullmatch(target)
    if match is None:
        return UrlRejected(FetchStatus.UNSAFE_TARGET, "unsafe: host")
    port = match.group(2)
    if port.startswith("0") or int(port) > MAX_PORT:
        return UrlRejected(FetchStatus.UNSAFE_TARGET, "unsafe: port")
    return f"https://{target}/"


class EgressProxy:
    """A per-render loopback proxy that only connects to validated public addresses."""

    def __init__(
        self,
        hosts: HostTable,
        allowed_ports: frozenset[int],
        *,
        connector: Connector = open_tcp,
        upstream: Proxy | None = None,
    ) -> None:
        self._hosts = hosts
        self._ports = allowed_ports
        self._connector = connector
        self._upstream = upstream
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._username = secrets.token_hex(8)
        self._password = secrets.token_urlsafe(24)
        self._token = base64.b64encode(f"{self._username}:{self._password}".encode()).decode()
        self.refusals: list[EgressRefusal] = []
        self.proxy_failed = False
        self.proxy_error = CONNECT_FAILED
        self.address: tuple[str, int] | None = None

    async def start(self) -> str:
        """Listen on an ephemeral loopback port; return the proxy URL (with credentials)."""
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0, limit=HEAD_LIMIT)
        host, port = self._server.sockets[0].getsockname()[:2]
        self.address = (str(host), int(port))
        return f"http://{self._username}:{self._password}@{host}:{port}"

    async def aclose(self) -> None:
        """Stop listening and drop every open connection."""
        if self._server is not None:
            self._server.close()
            self._server.abort_clients()
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._server is not None:
            await self._server.wait_closed()
            self._server = None

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            await self._serve(reader, writer)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
            pass  # a broken client connection only ends that connection
        finally:
            writer.close()
            if task is not None:
                self._tasks.discard(task)

    def _authorised(self, request: _Request) -> bool:
        """Constant-time check of ``Proxy-Authorization`` against this render's credentials."""
        expected = self._token.encode()
        ok = False
        for value in request.values("proxy-authorization"):
            scheme, _, token = value.partition(" ")
            # compare_digest on every value, so timing does not depend on where they differ.
            same = hmac.compare_digest(token.strip().encode("latin-1"), expected)
            ok = ok or (scheme.lower() == "basic" and same)
        return ok

    async def _serve(  # noqa: PLR0911 - one return per refusal
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        async with asyncio.timeout(HEAD_TIMEOUT_S):
            head = await reader.readuntil(b"\r\n\r\n")
        request = _parse_head(head)
        if request is None:
            writer.write(_REFUSED)
            return
        if not self._authorised(request):
            log.info("render_egress_auth_required")
            writer.write(_NEEDS_AUTH)
            return
        connect = request.method.upper() == "CONNECT"
        url = connect_url(request.target) if connect else request.target
        if isinstance(url, UrlRejected):
            reason = f"unsafe: redirect to {url.reason}"
            self._refuse(writer, f"https://{request.target}/", reason, FetchStatus.UNSAFE_TARGET)
            return
        if any("websocket" in v.lower() for v in request.values("upgrade")):
            self._refuse(writer, url, "unsafe: websocket", FetchStatus.UNSAFE_TARGET)
            return
        if not connect and not url.lower().startswith("http://"):
            self._refuse(writer, url, "unsafe: redirect to scheme", FetchStatus.UNSAFE_TARGET)
            return
        body = 0 if connect else _body_length(request)
        if body is None:
            log.info("render_egress_bad_framing")
            writer.write(_REFUSED)
            return
        target = normalise_url(url, self._ports)
        if isinstance(target, UrlRejected):
            reason = f"unsafe: redirect to {target.reason}"
            self._refuse(writer, url, reason, FetchStatus.UNSAFE_TARGET)
            return
        resolved = await self._hosts.lookup(target.host, is_ip=target.is_ip)
        if isinstance(resolved, ResolveFailed):
            self._refuse(writer, url, resolved.error, resolved.status)
            return
        upstream = await self._open(resolved.addresses, target.port)
        if upstream is None:
            writer.write(_BAD_GATEWAY)
            return
        up_reader, up_writer = upstream
        try:
            if connect:
                writer.write(_ESTABLISHED)
                await _pipe(reader, writer, up_reader, up_writer)
            else:
                up_writer.write(_rewrite(request, target.target, target.authority))
                head_request = request.method.upper() == "HEAD"
                await _exchange_once(
                    reader, writer, up_reader, up_writer, body, head_request=head_request
                )
        finally:
            up_writer.close()

    def _refuse(
        self, writer: asyncio.StreamWriter, url: str, error: str, status: FetchStatus
    ) -> None:
        self.refusals.append(EgressRefusal(url[:200], status, error))
        log.info("render_egress_refused", error=error)
        writer.write(_REFUSED)

    async def _open(self, addresses: tuple[str, ...], port: int) -> Streams | None:
        for address in addresses[:MAX_ADDRESS_ATTEMPTS]:
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT_S):
                    if self._upstream is None:
                        return await self._connector(address, port)
                    return await self._tunnel(address, port)
            except _UpstreamError as exc:
                self.proxy_failed, self.proxy_error = True, exc.error
                return None
            except (
                OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                ValueError,
            ):  # fmt: skip
                if self._upstream is not None:
                    self.proxy_failed, self.proxy_error = True, CONNECT_FAILED
                    return None
        return None

    async def _tunnel(self, address: str, port: int) -> Streams:
        """Open ``address:port`` through the configured upstream proxy (IP literal, no DNS)."""
        assert self._upstream is not None  # noqa: S101 - only called with an upstream
        parts = urlsplit(self._upstream.url.get_secret_value())
        reader, writer = await asyncio.open_connection(
            parts.hostname, parts.port or 3128, limit=UPSTREAM_HEAD_LIMIT
        )
        try:
            authority = f"[{address}]:{port}" if ":" in address else f"{address}:{port}"
            lines = [f"CONNECT {authority} HTTP/1.1", f"Host: {authority}"]
            if parts.username:
                user, password = unquote(parts.username), unquote(parts.password or "")
                token = base64.b64encode(f"{user}:{password}".encode()).decode()
                lines.append(f"Proxy-Authorization: Basic {token}")
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
            answer = await reader.readuntil(b"\r\n\r\n")
            status = answer.split(b"\r\n", 1)[0].split(b" ")[1:2]
            if status == [b"407"]:
                raise _UpstreamError(AUTH_REQUIRED)
            if status != [b"200"]:
                raise _UpstreamError(CONNECT_FAILED)
        except BaseException:
            writer.close()  # timeout, cancellation, oversized head or refusal: never leak it
            raise
        return reader, writer


def _body_length(request: _Request) -> int | None:
    """Return the request body length, or ``None`` for framing the proxy does not relay."""
    if request.values("transfer-encoding"):
        return None  # Chrome never sends chunked bodies over HTTP/1.1 to a proxy
    lengths = set(request.values("content-length"))
    if not lengths:
        return 0
    if len(lengths) != 1:
        return None
    (value,) = lengths
    return int(value) if value.isdigit() else None


def _rewrite(request: _Request, origin_target: str, authority: str) -> bytes:
    """Return the request head in origin form, proxy headers removed, ``Connection: close``."""
    lines = [f"{request.method} {origin_target} {request.version}", f"Host: {authority}"]
    lines += [f"{k}: {v}" for k, v in request.headers if k.lower() not in _HOP_HEADERS]
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


def _close_response_head(head: bytes) -> bytes:
    """Return a response head with hop-by-hop headers replaced by ``Connection: close``."""
    lines = head.decode("latin-1").split("\r\n")
    kept = [lines[0]]
    for line in lines[1:]:
        name, sep, _value = line.partition(":")
        if sep and name.strip().lower() not in _HOP_HEADERS:
            kept.append(line)
    kept += ["Connection: close", "Proxy-Connection: close"]
    return ("\r\n".join(kept) + "\r\n\r\n").encode("latin-1")


async def _pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while data := await src.read(CHUNK):
            dst.write(data)
            await dst.drain()
    except OSError:
        pass
    finally:
        dst.close()


async def _send_body(
    reader: asyncio.StreamReader, up_writer: asyncio.StreamWriter, length: int
) -> None:
    """Forward exactly ``length`` body bytes, then discard what the client sends until it closes.

    Anything after the body would be a second request on the connection, which was never
    validated: it is never forwarded.
    """
    try:
        remaining = length
        while remaining > 0:
            data = await reader.read(min(CHUNK, remaining))
            if not data:
                return
            up_writer.write(data)
            await up_writer.drain()
            remaining -= len(data)
        if await reader.read(CHUNK):
            log.info("render_egress_second_request_dropped")
            while await reader.read(CHUNK):
                pass
    except OSError:
        pass
    finally:
        up_writer.close()


def _response_length(head: bytes, *, head_request: bool) -> int | None:
    """Return the response body length, or ``None`` when it runs until the upstream closes."""
    status = head[9:12]
    if head_request or status in {b"204", b"304"}:
        return 0
    lengths: set[str] = set()
    for line in head.decode("latin-1").split("\r\n")[1:]:
        name, _sep, value = line.partition(":")
        name = name.strip().lower()
        if name == "transfer-encoding":
            return None
        if name == "content-length":
            lengths.add(value.strip())
    if len(lengths) == 1 and (value := lengths.pop()).isdigit():
        return int(value)
    return None


async def _relay_response(
    up_reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, head_request: bool
) -> None:
    """Relay one response, forcing ``Connection: close`` on every head, then end the exchange
    after its body (a keep-alive upstream is not waited for)."""
    try:
        while True:
            head = await up_reader.readuntil(b"\r\n\r\n")
            writer.write(_close_response_head(head))
            if not _INFORMATIONAL.match(head):
                break
        await writer.drain()
        remaining = _response_length(head, head_request=head_request)
        if remaining is None:
            await _pump(up_reader, writer)
            return
        while remaining > 0 and (data := await up_reader.read(min(CHUNK, remaining))):
            writer.write(data)
            await writer.drain()
            remaining -= len(data)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        writer.write(_BAD_GATEWAY)
    except OSError:
        pass
    finally:
        writer.close()


async def _exchange_once(  # noqa: PLR0913 - both stream pairs plus the request framing
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    up_reader: asyncio.StreamReader,
    up_writer: asyncio.StreamWriter,
    body: int,
    *,
    head_request: bool,
) -> None:
    async with asyncio.TaskGroup() as group:
        group.create_task(_send_body(reader, up_writer, body))
        group.create_task(_relay_response(up_reader, writer, head_request=head_request))


async def _pipe(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    up_reader: asyncio.StreamReader,
    up_writer: asyncio.StreamWriter,
) -> None:
    async with asyncio.TaskGroup() as group:
        group.create_task(_pump(reader, up_writer))
        group.create_task(_pump(up_reader, writer))
