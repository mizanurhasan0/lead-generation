"""``InPageTransport``, ``AutoTransport`` and the transport factory (02-maps.md section 3.2).

``in_page`` sends the fast request as a same-origin ``fetch`` from a real Chrome page already on
``https://www.google.com/maps?hl=en`` (consent handled once): real browser headers and TLS,
nothing altered. A consent page that cannot be refused blocks the transport itself
(``CONSENT_WALL``, its context retired); a slow answer is a timeout reported by the page.
``auto`` uses ``httpx`` and switches to ``in_page`` for the process lifetime after the first
``HTTP_403``, ``BOT_WALL`` or ``CONSENT_WALL`` answer.
"""

import asyncio
from collections.abc import Mapping
from contextlib import AsyncExitStack
from urllib.parse import urlencode

from leadatlas.domain import BlockKind, Clock, Proxy
from leadatlas.maps.browser import (
    MapsPage,
    NavigationFailedError,
    NavigationTimeoutError,
    PageClosedError,
)
from leadatlas.maps.browser_manager import BrowserManager
from leadatlas.maps.browser_playwright import EVALUATE_TIMEOUT_S
from leadatlas.maps.consent import ConsentHandler, ConsentOutcome
from leadatlas.maps.page_scripts import IN_PAGE_ABORT, IN_PAGE_FETCH
from leadatlas.maps.retry import TransportRefusedError
from leadatlas.maps.signals import Verdict, classify_http
from leadatlas.maps.transport import (
    GoogleTransport,
    HttpxTransport,
    TransportError,
    TransportResponse,
    fixed_user_agent,
)
from leadatlas.maps.tuning import IN_PAGE_EVALUATE_MARGIN_S, MapsTuning
from leadatlas.maps.urls import GOOGLE_ORIGIN, MAPS_HOME_PATH

SWITCH_KINDS = frozenset({BlockKind.HTTP_403, BlockKind.BOT_WALL, BlockKind.CONSENT_WALL})
_CONSENT_WALL = Verdict(BlockKind.CONSENT_WALL, "consent_unresolved")


def _page_timeout_ms(timeout_s: float) -> int:
    """The page-side abort timer: the request timeout, kept below the evaluate cap so that a
    slow answer is reported by the page (a timeout) instead of lost by a given-up ``evaluate``."""
    return int(min(timeout_s, EVALUATE_TIMEOUT_S - IN_PAGE_EVALUATE_MARGIN_S) * 1000)


class InPageTransport:
    """``GoogleTransport`` through ``fetch`` inside one long-lived Maps page.

    Proxies are not applied per request here: the page's context is direct (``proxy`` ignored).
    """

    def __init__(
        self,
        browsers: BrowserManager,
        clock: Clock,
        tuning: MapsTuning,
        *,
        origin: str = GOOGLE_ORIGIN,
    ) -> None:
        self._browsers = browsers
        self._clock = clock
        self._consent = ConsentHandler(clock)
        self._tuning = tuning
        self._home = f"{origin}{MAPS_HOME_PATH}?hl=en"
        self._lock = asyncio.Lock()
        self._stack: AsyncExitStack | None = None
        self._page: MapsPage | None = None
        self._abandoned = False

    async def get(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        timeout_s: float,
        proxy: Proxy | None = None,  # noqa: ARG002  # see the class docstring
    ) -> TransportResponse:
        """One same-origin ``fetch``; ``TransportError`` on timeout or a lost page,
        ``TransportRefusedError`` when the page itself is behind a consent wall."""
        full = f"{url}?{urlencode(dict(params))}" if params else url
        async with self._lock:
            page = await self._ensure_page()
            try:
                if self._abandoned:
                    # The last fetch outlived its evaluate call: stop it before another starts,
                    # so the page never runs two of our requests at once.
                    await page.evaluate(IN_PAGE_ABORT)
                    self._abandoned = False
                limit = self._tuning.max_payload_chars + 1
                page_ms = _page_timeout_ms(timeout_s)
                started = self._clock.now()
                raw = await page.evaluate(IN_PAGE_FETCH, [full, page_ms, limit])
                waited_ms = (self._clock.now() - started).total_seconds() * 1000
            except PageClosedError as exc:
                await self._reset()
                raise TransportError("connect") from exc
        self._abandoned = not isinstance(raw, Mapping)
        if raw is None and waited_ms >= page_ms:
            # No word from the page for the whole request time: the evaluate cap gave up. An
            # earlier ``None`` is a script lost to a navigation, which stays ``connect``.
            raise TransportError("timeout")
        return _response(raw)

    async def _ensure_page(self) -> MapsPage:
        if self._page is not None:
            return self._page
        stack = AsyncExitStack()
        try:
            session = await stack.enter_async_context(
                self._browsers.session(proxy=None, purpose="transport")
            )
            page = await session.new_page()
            await page.goto(self._home, timeout_s=self._tuning.nav_timeout_s)
            if await self._consent.handle(page) is ConsentOutcome.WALL:
                # 02 §7: nothing to retry. Close the walled context instead of pooling it.
                session.retire()
                raise TransportRefusedError(_CONSENT_WALL)
        except (NavigationTimeoutError, PageClosedError) as exc:
            await stack.aclose()
            raise TransportError("timeout") from exc
        except NavigationFailedError as exc:
            await stack.aclose()
            raise TransportError("connect") from exc
        except BaseException:
            await stack.aclose()
            raise
        self._stack, self._page = stack, page
        return page

    async def _reset(self) -> None:
        stack, self._stack, self._page = self._stack, None, None
        if stack is not None:
            await stack.aclose()

    async def aclose(self) -> None:
        """Close the page and release its context."""
        async with self._lock:
            await self._reset()


def _response(raw: object) -> TransportResponse:
    if not isinstance(raw, Mapping) or raw.get("ok") is not True:
        timed_out = isinstance(raw, Mapping) and raw.get("timeout") is True
        raise TransportError("timeout" if timed_out else "connect")
    status, url = raw.get("status"), raw.get("url")
    ctype, body = raw.get("content_type"), raw.get("body")
    return TransportResponse(
        status=status if isinstance(status, int) else 0,
        final_url=url if isinstance(url, str) else "",
        content_type=ctype if isinstance(ctype, str) else None,
        body=body if isinstance(body, str) else "",
    )


class AutoTransport:
    """``httpx`` first; ``in_page`` for the rest of the process after a transport refusal."""

    def __init__(self, primary: GoogleTransport, fallback: GoogleTransport) -> None:
        self._primary = primary
        self._fallback = fallback
        self.switched = False

    async def get(
        self,
        url: str,
        params: Mapping[str, str],
        *,
        timeout_s: float,
        proxy: Proxy | None = None,
    ) -> TransportResponse:
        """Send through the current transport; switch after ``HTTP_403``/``BOT_WALL``/consent."""
        if self.switched:
            return await self._fallback.get(url, params, timeout_s=timeout_s, proxy=proxy)
        answer = await self._primary.get(url, params, timeout_s=timeout_s, proxy=proxy)
        verdict = classify_http(answer)
        if verdict is not None and verdict.kind in SWITCH_KINDS:
            self.switched = True
        return answer

    async def aclose(self) -> None:
        """Close both transports when they can be closed."""
        for transport in (self._primary, self._fallback):
            closer = getattr(transport, "aclose", None)
            if closer is not None:
                await closer()


def build_fast_transport(
    tuning: MapsTuning,
    browsers: BrowserManager,
    clock: Clock,
    *,
    origin: str = GOOGLE_ORIGIN,
) -> GoogleTransport:
    """The transport named by ``maps_fast_transport``; the UA from ``maps_fast_user_agent``
    or, when unset, read once from the installed Chrome (D:S4).

    ``origin`` (``maps_google_origin``) is where the in-page transport keeps its Maps page.
    """
    source = (
        fixed_user_agent(tuning.fast_user_agent)
        if tuning.fast_user_agent is not None
        else browsers.user_agent
    )
    httpx_transport = HttpxTransport(source, max_body_chars=tuning.max_payload_chars)
    if tuning.fast_transport == "httpx":
        return httpx_transport
    in_page = InPageTransport(browsers, clock, tuning, origin=origin)
    if tuning.fast_transport == "in_page":
        return in_page
    return AutoTransport(httpx_transport, in_page)
