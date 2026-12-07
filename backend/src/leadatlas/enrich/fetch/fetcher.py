"""``HttpSafeFetcher``: SSRF-safe GET with IP pinning and manual redirects (04 sections 1.3-1.8)."""

import asyncio

import httpx
import structlog

from leadatlas.domain import (
    CircuitBreaker,
    Clock,
    FailureCause,
    FetchResult,
    FetchStatus,
    Proxy,
    ProxyPool,
    RateLimiter,
    Settings,
)
from leadatlas.domain.settings import parse_host_port
from leadatlas.enrich.fetch.call import (
    Call,
    HopCheck,
    PinningError,
    build_request,
    check_pinned,
    new_client,
    next_url,
)
from leadatlas.enrich.fetch.netguard import (
    HostResolver,
    ResolveFailed,
    SystemResolver,
    resolve_and_validate,
    resolve_gateway,
)
from leadatlas.enrich.fetch.outcome import (
    CAUGHT,
    HopOutcome,
    Redirect,
    classify_exception,
    total_timeout,
)
from leadatlas.enrich.fetch.response import BodyMode, handle_response
from leadatlas.enrich.fetch.throttle import NO_RECORD, SiteGate, failure, site_key
from leadatlas.enrich.fetch.urls import NormalisedUrl, UrlRejected, normalise_url

log = structlog.get_logger(__name__)

MAX_ADDRESS_ATTEMPTS = 3
TUNNEL_TLS_ERROR = "ssl: proxy tunnel cannot verify hostname"
PROXY_ANSWERS = {
    407: "proxy: auth required",
    502: "proxy: connect failed",
    503: "proxy: connect failed",
}

__all__ = ["HttpSafeFetcher", "PinningError", "check_pinned"]


class HttpSafeFetcher:
    """Implements ``domain.ports.SafeFetcher``; one GET per call, no retries, never raises for
    remote conditions."""

    def __init__(  # noqa: PLR0913 - signature fixed by 04-enrich.md section 1
        self,
        settings: Settings,
        limiter: RateLimiter,
        breaker: CircuitBreaker,
        clock: Clock,
        proxies: ProxyPool | None = None,
        *,
        resolver: HostResolver | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._gate = SiteGate(limiter, breaker)
        self._clock = clock
        self._proxies = proxies if settings.site_fetch_use_proxy else None
        self._resolver = resolver or SystemResolver(settings.dns_timeout_s)
        self._gateway = (
            None
            if settings.site_fetch_gateway is None
            else parse_host_port(settings.site_fetch_gateway)
        )
        self._transport = transport
        self._clients: dict[str | None, httpx.AsyncClient] = {}

    async def fetch(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        """Fetch one HTML page under a total budget of ``timeout_s``."""
        return await self._run(url, timeout_s, max_bytes, BodyMode.HTML, None)

    async def fetch_guarded(
        self, url: str, *, timeout_s: float, max_bytes: int, hop_check: HopCheck
    ) -> FetchResult:
        """Like ``fetch``, but ``hop_check`` may refuse each redirect hop before it is sent
        (the crawler's robots.txt rule for a new origin, 04 sections 4.7 and 4.10)."""
        return await self._run(url, timeout_s, max_bytes, BodyMode.HTML, hop_check)

    async def fetch_text(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult:
        """Fetch a plain-text file (robots.txt) with the same safety rules; text is in ``html``."""
        return await self._run(url, timeout_s, max_bytes, BodyMode.TEXT, None)

    async def aclose(self) -> None:
        """Close every HTTP client."""
        clients = list(self._clients.values())
        self._clients.clear()
        for client in clients:
            await client.aclose()

    async def _run(
        self, url: str, timeout_s: float, max_bytes: int, mode: BodyMode, check: HopCheck | None
    ) -> FetchResult:
        first = normalise_url(url, self._settings.fetch_allowed_ports)
        if isinstance(first, UrlRejected):
            return FetchResult(status=first.status, url=url, elapsed_ms=0, error=first.error)
        call = Call(first, {first.url}, timeout_s, max_bytes, mode, check)
        if self._proxies is not None:
            call.proxy = self._proxies.acquire(site_key(first.host))
        current = first
        for hop in range(self._settings.fetch_max_redirects + 1):
            if hop > 0 and call.hop_check is not None:
                refusal = await call.hop_check(current.url)
                if refusal is not None:
                    return self._result(
                        url, call, HopOutcome(FetchStatus.ERROR, refusal, NO_RECORD)
                    )
            key = site_key(current.host)
            refused = await self._gate.enter(key)
            if refused is not None:
                return self._result(url, call, HopOutcome(FetchStatus.ERROR, refused, NO_RECORD))
            outcome = await self._timed_hop(call, current, hop)
            await self._gate.record(key, outcome.verdict)
            self._report_proxy(call.proxy, outcome.proxy_ok)
            if isinstance(outcome, HopOutcome):
                if outcome.http_status is not None:
                    call.last_url = current.url
                return self._result(url, call, outcome)
            call.last_url = current.url
            nxt = next_url(call, current, outcome, self._settings.fetch_allowed_ports)
            if isinstance(nxt, HopOutcome):
                return self._result(url, call, nxt)
            current = nxt
        too_many = HopOutcome(FetchStatus.ERROR, "redirect: too many", NO_RECORD)
        return self._result(url, call, too_many)

    def _report_proxy(self, proxy: Proxy | None, ok: bool | None) -> None:
        if proxy is not None and ok is not None and self._proxies is not None:
            self._proxies.report(proxy, ok=ok)

    async def _timed_hop(self, call: Call, url: NormalisedUrl, hop: int) -> HopOutcome | Redirect:
        remaining = call.timeout_s - call.spent_s
        if remaining <= 0:  # nothing is sent, so nothing is recorded on the breaker
            return HopOutcome(FetchStatus.TIMEOUT, "timeout: total", NO_RECORD)
        started = self._clock.now()
        try:
            async with asyncio.timeout(remaining):
                return await self._hop(call, url, hop)
        except TimeoutError:
            return total_timeout()
        finally:
            call.spent_s += max((self._clock.now() - started).total_seconds(), 0.0)

    async def _hop(  # noqa: PLR0911 - one return per hop outcome kind
        self, call: Call, url: NormalisedUrl, hop: int
    ) -> HopOutcome | Redirect:
        if self._gateway is None:
            resolved = await resolve_and_validate(
                self._resolver, url.host, is_ip=url.is_ip, redirect=hop > 0
            )
        else:
            # site_fetch_gateway: the target is the configured gateway and nothing in the URL
            # has a say; no name of the page's is resolved and the public-address rule is the
            # gateway operator's.
            resolved = await resolve_gateway(self._resolver, self._gateway)
        if isinstance(resolved, ResolveFailed):
            verdict = NO_RECORD if resolved.unsafe else failure(FailureCause.CONNECTION)
            return HopOutcome(resolved.status, resolved.error, verdict)
        via_proxy = call.proxy is not None
        if via_proxy and url.scheme == "https":
            # httpcore's CONNECT tunnel sends the IP literal as TLS server name and ignores the
            # sni_hostname extension, so the certificate could not be checked against the real
            # host. Fail closed instead of weakening TLS or letting the proxy resolve (1.3).
            return HopOutcome(FetchStatus.SSL_ERROR, TUNNEL_TLS_ERROR, NO_RECORD)
        client = self._client(call.proxy)
        last_exc: BaseException | None = None
        for address in resolved.addresses[:MAX_ADDRESS_ATTEMPTS]:
            try:
                request = build_request(
                    client, self._settings, call, url, address, gateway=self._gateway
                )
                check_pinned(request, resolved.addresses)
                response = await client.send(request, stream=True)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                ssl_failure = classify_exception(exc, via_proxy=False).status
                if via_proxy or ssl_failure is FetchStatus.SSL_ERROR:
                    return classify_exception(exc, via_proxy=via_proxy)
                last_exc = exc
                continue
            except CAUGHT as exc:
                return classify_exception(exc, via_proxy=via_proxy)
            try:
                if via_proxy and response.status_code in PROXY_ANSWERS:
                    # A forward proxy answers for itself: not the target's fault (1.8).
                    error = PROXY_ANSWERS[response.status_code]
                    return HopOutcome(FetchStatus.ERROR, error, NO_RECORD, proxy_ok=False)
                return await handle_response(response, call.max_bytes, call.mode)
            except CAUGHT as exc:
                return classify_exception(exc, via_proxy=False)
            finally:
                await response.aclose()
        assert last_exc is not None  # noqa: S101 - the loop ran at least once
        return classify_exception(last_exc, via_proxy=via_proxy)

    def _client(self, proxy: Proxy | None) -> httpx.AsyncClient:
        label = None if proxy is None or self._transport is not None else proxy.label
        client = self._clients.get(label)
        if client is None:
            client = new_client(self._transport, None if label is None else proxy)
            self._clients[label] = client
        return client

    def _result(self, url: str, call: Call, outcome: HopOutcome) -> FetchResult:
        if outcome.status is not FetchStatus.HTTP:
            log.info("fetch_failed", status=outcome.status.value, error=outcome.error)
        return FetchResult(
            status=outcome.status,
            url=url,
            final_url=call.last_url,
            http_status=outcome.http_status,
            content_type=outcome.content_type,
            headers=outcome.headers,
            html=outcome.html,
            elapsed_ms=int(call.spent_s * 1000),
            error=outcome.error,
        )
