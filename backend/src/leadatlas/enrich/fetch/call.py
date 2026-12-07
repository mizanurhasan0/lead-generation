"""Per-call state and request construction for ``HttpSafeFetcher`` (04 sections 1.3-1.5)."""

import ipaddress
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urljoin

import httpx

from leadatlas.domain import ConfigError, FetchStatus, Proxy, Settings
from leadatlas.domain.settings import HostPort
from leadatlas.enrich.fetch.body import ACCEPT_ENCODING
from leadatlas.enrich.fetch.outcome import HopOutcome, Redirect
from leadatlas.enrich.fetch.response import BodyMode
from leadatlas.enrich.fetch.throttle import NO_RECORD
from leadatlas.enrich.fetch.urls import DEFAULT_PORTS, NormalisedUrl, UrlRejected, normalise_url

CONNECT_TIMEOUT_CAP_S = 5.0
MAX_COOKIES = 20
ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"
ACCEPT_LANGUAGE = "en,*;q=0.5"

HopCheck = Callable[[str], Awaitable[str | None]]
"""Asked before every redirect hop with the hop URL; returns an error text to refuse it."""


class PinningError(AssertionError):
    """The request URL is not one of the addresses validated for this hop (a programmer error)."""


@dataclass(slots=True)
class Call:
    """State of one ``fetch`` call: visited URLs, per-host cookies and measured time."""

    first: NormalisedUrl
    seen: set[str]
    timeout_s: float
    max_bytes: int
    mode: BodyMode
    hop_check: HopCheck | None = None
    jar: dict[str, dict[str, str]] = field(default_factory=dict)
    spent_s: float = 0.0
    last_url: str | None = None
    proxy: Proxy | None = None

    def cookie_count(self) -> int:
        """Return how many cookies the call holds."""
        return sum(len(c) for c in self.jar.values())

    def remember(self, host: str, cookies: tuple[tuple[str, str], ...]) -> bool:
        """Store cookies for ``host``; return whether any new value was set."""
        changed = False
        bucket = self.jar.setdefault(host, {})
        for name, value in cookies:
            full = name not in bucket and self.cookie_count() >= MAX_COOKIES
            if bucket.get(name) == value or full:
                continue
            bucket[name] = value
            changed = True
        return changed


def build_request(  # noqa: PLR0913 - one hop's request needs its URL, address and gateway
    client: httpx.AsyncClient,
    settings: Settings,
    call: Call,
    url: NormalisedUrl,
    address: str,
    *,
    gateway: HostPort | None = None,
) -> httpx.Request:
    """Return the GET for ``url`` pinned to ``address`` with the real Host and SNI (1.3).

    Through a ``gateway`` the request is sent to the gateway's port; the URL's own port then
    lives on in the ``Host`` header alone.
    """
    remaining = max(call.timeout_s - call.spent_s, 0.001)
    pinned = f"[{address}]" if ":" in address else address
    if gateway is not None:
        port = f":{gateway.port}"
    else:
        port = "" if url.port == DEFAULT_PORTS[url.scheme] else f":{url.port}"
    headers = {
        "User-Agent": settings.site_user_agent,
        "Accept": ACCEPT,
        "Accept-Language": ACCEPT_LANGUAGE,
        "Accept-Encoding": ACCEPT_ENCODING,
        "Host": url.authority,
    }
    cookies = call.jar.get(url.host)
    if cookies:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    extensions = {"sni_hostname": url.host} if url.scheme == "https" and not url.is_ip else {}
    timeout = httpx.Timeout(
        connect=min(CONNECT_TIMEOUT_CAP_S, remaining), read=remaining, write=remaining,
        pool=remaining,
    )  # fmt: skip
    return client.build_request(
        "GET", f"{url.scheme}://{pinned}{port}{url.target}",
        headers=headers, timeout=timeout, extensions=extensions,
    )  # fmt: skip


def check_pinned(request: httpx.Request, validated: tuple[str, ...]) -> None:
    """Refuse to send a request whose URL host is not a validated IP for this hop (1.3)."""
    try:
        host = str(ipaddress.ip_address(request.url.host))
    except ValueError as exc:
        msg = "request URL is not pinned to an IP literal"
        raise PinningError(msg) from exc
    if host not in {str(ipaddress.ip_address(a)) for a in validated}:
        msg = "request URL is pinned to an address that was not validated"
        raise PinningError(msg)


def _redirect_error(error: str, redirect: Redirect) -> HopOutcome:
    return HopOutcome(FetchStatus.ERROR, error, NO_RECORD, redirect.http_status)


def next_url(
    call: Call, current: NormalisedUrl, redirect: Redirect, ports: frozenset[int]
) -> NormalisedUrl | HopOutcome:
    """Validate a redirect target against 1.1 and the rules of 1.5."""
    new_cookie = call.remember(current.host, redirect.cookies)
    location = (redirect.location or "").strip()
    if not location:
        return _redirect_error("redirect: no location", redirect)
    try:
        joined = urljoin(current.url, location)
    except ValueError:
        joined = location
    target = normalise_url(joined, ports)
    if isinstance(target, UrlRejected):
        error = f"unsafe: redirect to {target.reason}"
        return HopOutcome(FetchStatus.UNSAFE_TARGET, error, NO_RECORD, redirect.http_status)
    if current.scheme == "https" and target.scheme == "http":
        return _redirect_error("redirect: https downgrade", redirect)
    if target.url in call.seen and not new_cookie:
        return _redirect_error("redirect: loop", redirect)
    call.seen.add(target.url)
    return target


def new_client(
    transport: httpx.AsyncBaseTransport | None, proxy: Proxy | None
) -> httpx.AsyncClient:
    """Return a client with redirects, environment proxies, keep-alive and cookies off."""
    # Keep-alive is off: the pool is keyed by IP origin, so a TLS connection opened for one
    # virtual host must never be reused for another host on the same address (1.3).
    limits = httpx.Limits(max_keepalive_connections=0)
    # The client's own cookie jar would key cookies by the pinned IP and leak them to other
    # hosts on that address; cookies live only in the per-call jar (1.4).
    no_cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
    try:
        return httpx.AsyncClient(
            follow_redirects=False, trust_env=False, http2=False, verify=True, limits=limits,
            transport=transport, cookies=no_cookies,
            proxy=proxy.url.get_secret_value() if proxy is not None else None,
        )  # fmt: skip
    except ImportError as exc:  # SOCKS support (socksio) is not installed
        msg = f"proxy {proxy.label if proxy else ''} needs an unavailable transport"
        raise ConfigError(msg) from exc
