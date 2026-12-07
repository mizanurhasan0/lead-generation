"""One page navigation: wait strategy, wall checks and the post-hoc address check (04 3)."""

import contextlib

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from leadatlas.domain import Clock, FailureCause, FetchStatus, Settings
from leadatlas.enrich.fetch.botwall import detect_bot_wall
from leadatlas.enrich.fetch.decode import HTML_TYPES, cut_at_last_tag_end, media_type
from leadatlas.enrich.fetch.netguard import is_public_ip
from leadatlas.enrich.fetch.outcome import HopOutcome
from leadatlas.enrich.fetch.response import kept_headers
from leadatlas.enrich.fetch.throttle import NO_RECORD, SUCCESS, failure
from leadatlas.enrich.render.browser import DialogLike, PageLike, ResponseLike
from leadatlas.enrich.render.egress import EgressLike
from leadatlas.enrich.render.navigation import navigation_failure, navigation_timeout
from leadatlas.enrich.render.routing import POST_CHECKED_TYPES, Refusal, RequestGuard

NAVIGATION_RESERVE_S = 3.0
MIN_NAVIGATION_S = 1.0
SETTLE_RESERVE_S = 1.0
VISIBLE_TEXT_READY = "document.body !== null && document.body.innerText.length >= 200"
_SERVER_ERROR_MIN = 500
BAD_GATEWAY = 502
_CLIENT_ERROR_MIN = 400


def cut_dom(html: str, max_chars: int) -> tuple[str, bool]:
    """Return the DOM cut at the last ``>`` within ``max_chars``, and whether it was cut."""
    if len(html) <= max_chars:
        return html, False
    return cut_at_last_tag_end(html[:max_chars]), True


class PageSession:
    """Drives one page through 04 section 3's wait strategy without sending any input."""

    def __init__(
        self, page: PageLike, settings: Settings, clock: Clock, *, egress: EgressLike
    ) -> None:
        self._page = page
        self._settings = settings
        self._clock = clock
        self._egress = egress
        self._responses: list[ResponseLike] = []
        self.download = False
        page.on("dialog", self._dismiss)
        page.on("response", self._on_response)
        page.on("download", self._on_download)

    async def _dismiss(self, dialog: DialogLike) -> None:
        try:
            await dialog.dismiss()
        except PlaywrightError:
            return

    def _on_response(self, response: ResponseLike) -> None:
        if response.request.resource_type in POST_CHECKED_TYPES:
            self._responses.append(response)

    def _on_download(self, _download: object) -> None:
        self.download = True

    async def run(  # noqa: PLR0911 - one return per navigation outcome
        self, url: str, timeout_s: float, guard: RequestGuard
    ) -> tuple[HopOutcome, str | None]:
        """Navigate, wait and return the outcome and the page's final URL."""
        started = self._clock.now()
        nav_s = max(timeout_s - NAVIGATION_RESERVE_S, MIN_NAVIGATION_S)
        try:
            response = await self._page.goto(
                url, wait_until="domcontentloaded", timeout=nav_s * 1000
            )
        except PlaywrightTimeout:
            return navigation_timeout(), None
        except PlaywrightError as exc:
            if self._egress.proxy_failed:
                return self._proxy_failure(), None
            return navigation_failure(str(exc), guard.blocked_navigation or self._refusal()), None
        if self._egress.proxy_failed and response is not None and response.status == BAD_GATEWAY:
            return self._proxy_failure(), None
        if response is None:
            return HopOutcome(
                FetchStatus.ERROR, "render: no response", failure(FailureCause.OTHER)
            ), None
        headers = await response.all_headers()
        early = await self._judge(response.status, headers)
        if early is not None:
            return early, self._page.url
        remaining = timeout_s - (self._clock.now() - started).total_seconds()
        await self._settle(remaining)
        final_url = self._page.url
        if final_url.startswith(("http://", "https://")):
            refusal = await guard.check(final_url)
            if refusal is not None:
                return HopOutcome(refusal.status, refusal.error, NO_RECORD), None
        return await self._finish(response.status, headers), final_url

    async def _judge(self, status: int, headers: dict[str, str]) -> HopOutcome | None:
        ctype = headers.get("content-type")
        kept = kept_headers(headers.items())
        wall = detect_bot_wall(status, headers, await self._page.content())
        if wall is not None:
            return HopOutcome(
                FetchStatus.BLOCKED, wall.detail, failure(wall.cause), status, ctype, kept
            )
        if status >= _SERVER_ERROR_MIN:
            return HopOutcome(
                FetchStatus.ERROR,
                f"http: {status}",
                failure(FailureCause.HTTP_5XX),
                status,
                ctype,
                kept,
            )
        if status >= _CLIENT_ERROR_MIN:
            return HopOutcome(FetchStatus.ERROR, f"http: {status}", SUCCESS, status, ctype, kept)
        mtype = media_type(ctype)
        if self.download or (mtype is not None and mtype not in HTML_TYPES):
            error = "non_html: download" if self.download else f"non_html: {mtype}"
            return HopOutcome(FetchStatus.NON_HTML, error, SUCCESS, status, ctype, kept)
        return None

    async def _settle(self, remaining_s: float) -> None:
        with contextlib.suppress(PlaywrightTimeout):  # a busy page is still rendered (step 3)
            await self._page.wait_for_load_state(
                "networkidle", timeout=self._settings.render_networkidle_s * 1000
            )
        settle_s = min(self._settings.render_settle_s, remaining_s - SETTLE_RESERVE_S)
        if settle_s <= 0:
            return
        with contextlib.suppress(PlaywrightTimeout):  # thin pages are returned as they are (step 4)
            await self._page.wait_for_function(VISIBLE_TEXT_READY, timeout=settle_s * 1000)

    async def _finish(self, status: int, headers: dict[str, str]) -> HopOutcome:
        ctype = headers.get("content-type")
        kept = kept_headers(headers.items())
        html = await self._page.content()
        wall = detect_bot_wall(status, headers, html)
        if wall is not None:
            return HopOutcome(
                FetchStatus.BLOCKED, wall.detail, failure(wall.cause), status, ctype, kept
            )
        if not await self._addresses_public():
            error = "unsafe: browser reached non-public address"
            return HopOutcome(FetchStatus.UNSAFE_TARGET, error, NO_RECORD, status, ctype, kept)
        html, cut = cut_dom(html, self._settings.fetch_max_bytes)
        if cut:
            error = f"too_large: cut at {self._settings.fetch_max_bytes} bytes"
            return HopOutcome(
                FetchStatus.TOO_LARGE, error, SUCCESS, status, ctype, kept, html, True
            )
        return HopOutcome(FetchStatus.RENDERED, None, SUCCESS, status, ctype, kept, html, True)

    def _proxy_failure(self) -> HopOutcome:
        """The upstream proxy failed (``proxy: connect failed`` or ``proxy: auth required``)."""
        return HopOutcome(FetchStatus.ERROR, self._egress.proxy_error, NO_RECORD, proxy_ok=False)

    def _refusal(self) -> Refusal | None:
        """The egress proxy's latest refusal: why a navigation through it failed."""
        refusals = self._egress.refusals
        return Refusal(refusals[-1].status, refusals[-1].error) if refusals else None

    async def _addresses_public(self) -> bool:
        """Second layer behind the egress proxy: any peer that is not the proxy itself must be
        public (a connection that somehow bypassed the proxy is caught here)."""
        proxy = self._egress.address
        for response in self._responses:
            addr = await response.server_addr()
            if addr is None or (proxy is not None and (addr["ipAddress"], addr["port"]) == proxy):
                continue
            if not is_public_ip(addr["ipAddress"]):
                return False
        return True
