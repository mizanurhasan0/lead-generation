"""``PlaywrightPageRenderer``: render one page in headless Chrome (04-enrich.md section 3).

The renderer never sends input of any kind and never waits out a challenge: a wall returns
``BLOCKED`` at once. Pre-flight safety is identical to the fetcher's; every connection Chrome
makes goes through a per-render egress proxy that applies the same rules (``egress.py``).
"""

import asyncio
import re
from dataclasses import dataclass

import structlog
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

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
from leadatlas.enrich.fetch.netguard import (
    HostResolver,
    ResolveFailed,
    SystemResolver,
    resolve_and_validate,
)
from leadatlas.enrich.fetch.outcome import HopOutcome
from leadatlas.enrich.fetch.throttle import NO_RECORD, SiteGate, failure, site_key
from leadatlas.enrich.fetch.urls import NormalisedUrl, UrlRejected, normalise_url
from leadatlas.enrich.render.browser import BrowserLauncher, BrowserLike, ContextLike
from leadatlas.enrich.render.egress import (
    EgressFactory,
    EgressLike,
    EgressProxy,
    browser_proxy,
)
from leadatlas.enrich.render.hosts import HostTable
from leadatlas.enrich.render.launcher import PlaywrightLauncher
from leadatlas.enrich.render.routing import (
    Forward,
    RequestGuard,
    block_web_socket,
    continue_route,
)
from leadatlas.enrich.render.session import PageSession

log = structlog.get_logger(__name__)

VIEWPORT = {"width": 1366, "height": 900}
UNAVAILABLE = "render: browser unavailable"
GATEWAY_ERROR = "render: site_fetch_gateway is set"


class PlaywrightPageRenderer:
    """Implements ``domain.ports.PageRenderer`` and ``domain.ports.BrowserLifecycle``."""

    def __init__(  # noqa: PLR0913 - signature fixed by 04-enrich.md section 3
        self,
        settings: Settings,
        limiter: RateLimiter,
        breaker: CircuitBreaker,
        clock: Clock,
        proxies: ProxyPool | None = None,
        *,
        resolver: HostResolver | None = None,
        launcher: BrowserLauncher | None = None,
        forward: Forward = continue_route,
        egress: EgressFactory | None = None,
    ) -> None:
        self._settings = settings
        self._gate = SiteGate(limiter, breaker)
        self._clock = clock
        self._proxies = proxies if settings.site_fetch_use_proxy else None
        self._resolver = resolver or SystemResolver(settings.dns_timeout_s)
        self._launcher = launcher or PlaywrightLauncher()
        self._forward = forward
        self._egress = egress or _default_egress(settings)
        self._semaphore = asyncio.Semaphore(settings.render_concurrency)
        self._lock = asyncio.Lock()
        self._browser: BrowserLike | None = None
        self._unavailable = False
        self._contexts: set[ContextLike] = set()

    async def render(self, url: str, *, timeout_s: float) -> FetchResult:
        """Render ``url``; every failure is a result value."""
        target = normalise_url(url, self._settings.fetch_allowed_ports)
        if isinstance(target, UrlRejected):
            return FetchResult(status=target.status, url=url, elapsed_ms=0, error=target.error)
        key = site_key(target.host)
        proxy = self._proxies.acquire(key) if self._proxies is not None else None
        if proxy is not None and proxy.scheme.startswith("socks"):
            error = "proxy: socks unsupported by renderer"  # the egress chains HTTP proxies only
            return FetchResult(status=FetchStatus.ERROR, url=url, elapsed_ms=0, error=error)
        refused = await self._gate.enter(key)
        if refused is not None:
            return FetchResult(status=FetchStatus.ERROR, url=url, elapsed_ms=0, error=refused)
        started = self._clock.now()
        outcome, final_url = await self._attempt(target, timeout_s, proxy)
        await self._gate.record(key, outcome.verdict)
        if proxy is not None and outcome.proxy_ok is not None and self._proxies is not None:
            self._proxies.report(proxy, ok=outcome.proxy_ok)
        elapsed = max((self._clock.now() - started).total_seconds(), 0.0)
        return FetchResult(
            status=outcome.status, url=url, final_url=final_url, http_status=outcome.http_status,
            content_type=outcome.content_type, headers=outcome.headers, html=outcome.html,
            elapsed_ms=int(elapsed * 1000), error=outcome.error,
        )  # fmt: skip

    async def _attempt(
        self, target: NormalisedUrl, timeout_s: float, proxy: Proxy | None
    ) -> tuple[HopOutcome, str | None]:
        if self._settings.site_fetch_gateway is not None:
            # Fail closed, before anything is resolved: Chrome resolves and connects on its own,
            # so a render escalation could never be kept on the gateway.
            return HopOutcome(FetchStatus.ERROR, GATEWAY_ERROR, NO_RECORD), None
        resolved = await resolve_and_validate(self._resolver, target.host, is_ip=target.is_ip)
        if isinstance(resolved, ResolveFailed):
            verdict = NO_RECORD if resolved.unsafe else failure(FailureCause.CONNECTION)
            return HopOutcome(resolved.status, resolved.error, verdict), None
        async with self._semaphore:
            browser = await self._ensure_browser()
            if browser is None:
                return HopOutcome(FetchStatus.ERROR, UNAVAILABLE, NO_RECORD), None
            hosts = HostTable(self._resolver)
            hosts.trust(target.host, resolved)
            guard = RequestGuard(hosts, self._settings.fetch_allowed_ports, self._forward)
            render = _Render(guard, self._egress(hosts, proxy))
            try:
                async with asyncio.timeout(timeout_s):
                    return await self._in_context(browser, render, target, timeout_s)
            except TimeoutError:
                return _failed(FetchStatus.TIMEOUT, "timeout: total", FailureCause.TIMEOUT), None
            finally:
                await render.egress.aclose()

    async def _in_context(
        self, browser: BrowserLike, render: "_Render", target: NormalisedUrl, timeout_s: float
    ) -> tuple[HopOutcome, str | None]:
        options: dict[str, object] = {
            "service_workers": "block", "accept_downloads": False, "ignore_https_errors": False,
            "viewport": VIEWPORT,
            "proxy": browser_proxy(await render.egress.start()),
        }  # fmt: skip
        try:
            context = await browser.new_context(**options)
        except PlaywrightError:
            return HopOutcome(FetchStatus.ERROR, UNAVAILABLE, NO_RECORD), None
        self._contexts.add(context)
        try:
            await context.route_web_socket(re.compile(".*"), block_web_socket)
            await context.route("**/*", render.guard.handle)
            page = await context.new_page()
            session = PageSession(page, self._settings, self._clock, egress=render.egress)
            return await session.run(target.url, timeout_s, render.guard)
        except PlaywrightTimeout:
            return _failed(FetchStatus.TIMEOUT, "timeout: navigation", FailureCause.TIMEOUT), None
        except PlaywrightError as exc:
            log.info("render_failed", reason=str(exc)[:120])
            return _failed(FetchStatus.ERROR, "render: page failed", FailureCause.OTHER), None
        finally:
            self._contexts.discard(context)
            await _close_quietly(context)

    async def _ensure_browser(self) -> BrowserLike | None:
        async with self._lock:
            if self._unavailable:
                return None
            if self._browser is not None and self._browser.is_connected():
                return self._browser
            relaunch = self._browser is not None
            try:
                self._browser = await self._launcher.launch()
            except (PlaywrightError, RuntimeError, OSError) as exc:
                if relaunch:
                    self._browser = None
                self._unavailable = True
                log.warning("render_browser_unavailable", reason=str(exc)[:200])
                return None
            return self._browser

    async def close_contexts(self) -> int:
        """Close every open browser context and return how many were open; idempotent."""
        contexts = list(self._contexts)
        self._contexts.clear()
        for context in contexts:
            await _close_quietly(context)
        return len(contexts)

    async def aclose(self) -> None:
        """Close all contexts and the browser."""
        await self.close_contexts()
        self._browser = None
        await self._launcher.aclose()


async def _close_quietly(context: ContextLike) -> None:
    try:
        await context.close()
    except PlaywrightError:
        log.debug("render_context_close_failed")


def _failed(status: FetchStatus, error: str, cause: FailureCause) -> HopOutcome:
    return HopOutcome(status, error, failure(cause))


@dataclass(frozen=True, slots=True)
class _Render:
    guard: RequestGuard
    egress: EgressLike


def _default_egress(settings: Settings) -> EgressFactory:
    def make(hosts: HostTable, upstream: Proxy | None) -> EgressLike:
        return EgressProxy(hosts, settings.fetch_allowed_ports, upstream=upstream)

    return make
