"""The fast-search transport over plain ``httpx`` (02-maps.md section 3.2, ADR-0001, D:S4).

No cookies (the jar refuses every cookie), no attestation headers, no TLS impersonation, and the
User-Agent of the installed Chrome (or ``maps_fast_user_agent``), never a ``HeadlessChrome`` one.
Redirects are followed by hand, at most two same-site hops; a hop to ``/sorry/`` or a consent
host is returned as is so block classification sees it.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from typing import Literal, Protocol
from urllib.parse import urljoin, urlsplit

import httpx

from leadatlas.domain import ConfigError, Proxy
from leadatlas.maps.tuning import CONNECT_TIMEOUT_S, MAX_SAME_SITE_HOPS
from leadatlas.maps.urls import MAPS_HOSTS

TransportErrorKind = Literal["timeout", "connect"]
UserAgentSource = Callable[[], Awaitable[str]]
"""Returns the user agent of the installed Chrome (read once, then cached by the caller)."""

ACCEPT = "application/json,text/plain,*/*"
ACCEPT_LANGUAGE = "en-US,en;q=0.9"
REFERER = "https://www.google.com/maps"
HEADLESS_MARKER = "HeadlessChrome"
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


@dataclass(frozen=True, slots=True)
class TransportResponse:
    """What block classification and the parser need from one HTTP answer."""

    status: int
    final_url: str
    content_type: str | None
    body: str
    location: str | None = None


class TransportError(Exception):
    """The request did not produce an HTTP answer (``timeout`` or ``connect``).

    ``connect`` covers every ``httpx.RequestError`` that is not a timeout: a connection that
    failed, a protocol or proxy error, and a body that could not be decoded.
    """

    def __init__(self, kind: TransportErrorKind) -> None:
        super().__init__(kind)
        self.kind: TransportErrorKind = kind


class GoogleTransport(Protocol):
    """Sends one GET to Google; raises ``TransportError`` when no answer arrives."""

    async def get(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        timeout_s: float,
        proxy: Proxy | None = None,
    ) -> TransportResponse:
        """Return the final answer after at most two same-site redirect hops."""


class HttpxTransport:
    """``GoogleTransport`` over ``httpx.AsyncClient``; one client per proxy, cookies refused."""

    def __init__(
        self,
        user_agent: UserAgentSource,
        *,
        max_body_chars: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._user_agent_source = user_agent
        self._user_agent: str | None = None
        self._ua_lock = asyncio.Lock()
        self._max_body_chars = max_body_chars
        self._transport = transport
        self._clients: dict[str | None, httpx.AsyncClient] = {}

    async def get(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        timeout_s: float,
        proxy: Proxy | None = None,
    ) -> TransportResponse:
        """Send the request with ordinary browser headers; see the module docstring."""
        client = await self._client(proxy)
        try:
            async with asyncio.timeout(timeout_s):
                return await self._follow(client, url, dict(params))
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise TransportError("timeout") from exc
        except httpx.RequestError as exc:
            # Every ``RequestError`` means "no usable answer": the ``TransportError`` family
            # (connection, protocol, proxy) and e.g. a ``DecodingError`` on a garbled body.
            raise TransportError("connect") from exc

    async def aclose(self) -> None:
        """Close every client."""
        clients, self._clients = self._clients, {}
        for client in clients.values():
            await client.aclose()

    async def _follow(
        self, client: httpx.AsyncClient, url: str, params: dict[str, str]
    ) -> TransportResponse:
        response = await self._send(client, url, params)
        for _ in range(MAX_SAME_SITE_HOPS):
            target = response.location
            if response.status not in _REDIRECTS or target is None:
                break
            if not _same_site(target, response.final_url):
                break
            response = await self._send(client, target, None)
        return response

    async def _send(
        self, client: httpx.AsyncClient, url: str, params: dict[str, str] | None
    ) -> TransportResponse:
        async with client.stream("GET", url, params=params) as response:
            body = await self._read_capped(response)
            location = response.headers.get("location")
            return TransportResponse(
                status=response.status_code,
                final_url=str(response.url),
                content_type=response.headers.get("content-type"),
                body=body,
                location=None if location is None else urljoin(str(response.url), location),
            )

    async def _read_capped(self, response: httpx.Response) -> str:
        # One char per byte at least, so max + 1 bytes is enough to trip the parser's size guard.
        limit = self._max_body_chars + 1
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= limit:
                break
        text = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
        return text[:limit]

    async def _client(self, proxy: Proxy | None) -> httpx.AsyncClient:
        key = None if proxy is None else proxy.label
        client = self._clients.get(key)
        if client is not None:
            return client
        header_ua = await self.user_agent()
        # A concurrent first request may have built the client while this one waited; from here
        # to the store there is no await, so a key never gets a second client.
        client = self._clients.get(key)
        if client is not None:
            return client
        client = httpx.AsyncClient(
            headers={
                "User-Agent": header_ua,
                "Accept": ACCEPT,
                "Accept-Language": ACCEPT_LANGUAGE,
                "Referer": REFERER,
            },
            follow_redirects=False,
            timeout=httpx.Timeout(None, connect=CONNECT_TIMEOUT_S),
            proxy=None if proxy is None else proxy.url.get_secret_value(),
            transport=self._transport,
            trust_env=False,
        )
        client.cookies.jar.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self._clients[key] = client
        return client

    async def user_agent(self) -> str:
        """The User-Agent header, read once from the source; a headless UA is a ``ConfigError``."""
        async with self._ua_lock:
            if self._user_agent is None:
                value = (await self._user_agent_source()).strip()
                if not value or HEADLESS_MARKER in value:
                    msg = "maps fast transport needs the installed Chrome's own (headed) user agent"
                    raise ConfigError(msg)
                self._user_agent = value
            return self._user_agent


def _same_site(url: str, current: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host not in MAPS_HOSTS and host != (urlsplit(current).hostname or "").lower():
        return False
    return not parts.path.startswith("/sorry/")


def fixed_user_agent(value: str) -> UserAgentSource:
    """A ``UserAgentSource`` for a configured ``maps_fast_user_agent``."""

    async def source() -> str:
        return value

    return source
