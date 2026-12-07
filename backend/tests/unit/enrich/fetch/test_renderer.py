# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""``PlaywrightPageRenderer`` with recording browser fakes (04-enrich.md section 3)."""

from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from pydantic import SecretStr

from leadatlas.domain import (
    BreakerDecision,
    BreakerState,
    FailureCause,
    FetchStatus,
    Proxy,
    Settings,
)
from leadatlas.enrich.render.egress import EgressRefusal
from leadatlas.enrich.render.hosts import HostTable
from leadatlas.enrich.render.renderer import PlaywrightPageRenderer
from tests.fakes import FakeCircuitBreaker, FakeClock, FakeProxyPool, FakeRateLimiter
from tests.unit.enrich.fetch.browser_fakes import (
    FakeBrowser,
    FakeEgress,
    FakeLauncher,
    FakeRequest,
    FakeResponse,
    PageScript,
)
from tests.unit.enrich.fetch.helpers import PUBLIC_IP, FakeResolver, fixture_text

URL = "https://shop.example-cafe.com/"
KEY = "site:example-cafe.com"
RENDERED = fixture_text("csr_shell/home.rendered.html")


class Egress(FakeEgress):
    """``FakeEgress`` plus the upstream failure text and an optional proxy URL to hand out."""

    def __init__(self, hosts: object, upstream: object, script: dict[str, Any] | None) -> None:
        super().__init__(hosts, upstream, script)
        script = script or {}
        self.proxy_error: str = str(script.get("proxy_error", "proxy: connect failed"))
        self._url = str(script.get("url", "http://127.0.0.1:9"))

    async def start(self) -> str:
        return self._url


class Rig:
    """A renderer over fake browser objects."""

    def __init__(
        self,
        *scripts: PageScript,
        settings: Settings | None = None,
        resolver: FakeResolver | None = None,
        launcher: FakeLauncher | None = None,
        proxies: FakeProxyPool | None = None,
        egress_script: dict[str, object] | None = None,
    ) -> None:
        self.browser = FakeBrowser(list(scripts) or [PageScript()])
        self.launcher = launcher or FakeLauncher([self.browser])
        self.breaker = FakeCircuitBreaker()
        self.limiter = FakeRateLimiter()
        self.resolver = resolver or FakeResolver(
            {"evil-cafe.com": ("10.0.0.7",)}, default=(PUBLIC_IP,)
        )
        self.egresses: list[Egress] = []

        def egress(hosts: HostTable, upstream: Proxy | None) -> Egress:
            made = Egress(hosts, upstream, egress_script)
            self.egresses.append(made)
            return made

        self.renderer = PlaywrightPageRenderer(
            settings or Settings(),
            self.limiter,
            self.breaker,
            FakeClock(),
            proxies,
            resolver=self.resolver,
            launcher=self.launcher,
            egress=egress,
        )


async def test_renders_with_isolated_context_and_waits() -> None:
    rig = Rig(PageScript(contents=["<div id=root></div>", RENDERED]))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert result.status is FetchStatus.RENDERED
    assert result.html == RENDERED
    assert (result.final_url, result.http_status, result.error) == (URL, 200, None)
    (context,) = rig.browser.contexts
    assert context.options == {
        "service_workers": "block",
        "accept_downloads": False,
        "ignore_https_errors": False,
        "viewport": {"width": 1366, "height": 900},
        "proxy": {"server": "http://127.0.0.1:9", "bypass": "<-loopback>"},
    }
    assert context.ws_blocked
    assert rig.egresses[0].closed
    assert context.closed
    page = context.page
    assert page is not None
    assert page.calls[0] == f"goto {URL} domcontentloaded 17000.0"
    assert "load_state networkidle 2000.0" in page.calls
    assert "function 8000.0" in page.calls
    assert rig.breaker.successes == [KEY]
    assert rig.limiter.acquired == [KEY]
    assert await rig.renderer.close_contexts() == 0


async def test_renderer_blocks_resources() -> None:
    subrequests = [
        FakeRequest(URL, "document", navigation=True),
        FakeRequest("https://shop.example-cafe.com/app.js", "script"),
        FakeRequest("https://cdn.example-cafe.com/api", "fetch"),
        FakeRequest("https://shop.example-cafe.com/logo.png", "image"),
        FakeRequest("https://fonts.example-cafe.com/a.woff2", "font"),
        FakeRequest("https://shop.example-cafe.com/s.css", "stylesheet"),
        FakeRequest("wss://shop.example-cafe.com/ws", "websocket"),
        FakeRequest("https://shop.example-cafe.com/x", "other"),
        FakeRequest("https://evil-cafe.com/steal", "xhr"),
        FakeRequest("http://127.0.0.1:8080/admin", "fetch"),
        FakeRequest("data:text/javascript,1", "script"),
        FakeRequest("https://evil-cafe.com/second", "script"),
    ]
    rig = Rig(PageScript(subrequests=subrequests, contents=[RENDERED]))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert result.status is FetchStatus.RENDERED
    outcomes = {r.request.url: r.outcome for r in rig.browser.contexts[0].routes}
    assert outcomes == {
        URL: "continue",
        "https://shop.example-cafe.com/app.js": "continue",
        "https://cdn.example-cafe.com/api": "continue",
        "https://shop.example-cafe.com/logo.png": "abort",
        "https://fonts.example-cafe.com/a.woff2": "abort",
        "https://shop.example-cafe.com/s.css": "abort",
        "wss://shop.example-cafe.com/ws": "abort",
        "https://shop.example-cafe.com/x": "abort",
        "https://evil-cafe.com/steal": "abort",
        "http://127.0.0.1:8080/admin": "abort",
        "data:text/javascript,1": "abort",
        "https://evil-cafe.com/second": "abort",
    }
    # host checks are cached per call: the pre-flight plus one lookup per new host
    assert rig.resolver.calls == ["shop.example-cafe.com", "cdn.example-cafe.com", "evil-cafe.com"]


async def test_renderer_returns_blocked_without_input() -> None:
    wall = fixture_text("wall_cloudflare.html")
    rig = Rig(PageScript(contents=[wall], response=FakeResponse(status=403)))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (FetchStatus.BLOCKED, "blocked: cloudflare challenge")
    page = rig.browser.contexts[0].page
    assert page is not None
    assert page.forbidden == []
    assert not any(c.startswith(("load_state", "function")) for c in page.calls)
    assert rig.breaker.failures == [(KEY, FailureCause.BOT_WALL)]

    # A challenge that appears after a script redirect is caught by the second check.
    late = Rig(PageScript(contents=["<html><body>loading</body></html>", wall]))
    result = await late.renderer.render(URL, timeout_s=20)
    assert result.status is FetchStatus.BLOCKED
    assert late.browser.contexts[0].page is not None
    assert late.browser.contexts[0].page.forbidden == []


async def test_dialogs_are_dismissed() -> None:
    rig = Rig(PageScript(contents=[RENDERED]))
    await rig.renderer.render(URL, timeout_s=20)
    assert rig.browser.contexts[0].script.dialog.dismissed


async def test_renderer_non_public_server_addr() -> None:
    events = [
        FakeResponse(ip=PUBLIC_IP, request=FakeRequest(URL, "document")),
        FakeResponse(ip="10.1.1.1", request=FakeRequest("https://api.example-cafe.com/", "xhr")),
        FakeResponse(ip="10.1.1.2", request=FakeRequest("https://img.example-cafe.com/", "image")),
    ]
    rig = Rig(PageScript(contents=[RENDERED], events=events))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (
        FetchStatus.UNSAFE_TARGET,
        "unsafe: browser reached non-public address",
    )
    assert result.html is None
    assert rig.breaker.successes == []
    assert rig.breaker.failures == []

    unknown = Rig(PageScript(contents=[RENDERED], events=[FakeResponse(ip=None)]))
    assert (await unknown.renderer.render(URL, timeout_s=20)).status is FetchStatus.RENDERED


async def test_preflight_rules() -> None:
    rig = Rig()
    for url, status, error in [
        ("ftp://shop.example-cafe.com/", FetchStatus.UNSAFE_TARGET, "unsafe: scheme"),
        ("https://evil-cafe.com/", FetchStatus.UNSAFE_TARGET, "unsafe: non-public address"),
        ("https://gone-cafe.com/", FetchStatus.DNS_ERROR, "dns: no such host"),
    ]:
        if url == "https://gone-cafe.com/":
            rig = Rig(resolver=FakeResolver({}))
        result = await rig.renderer.render(url, timeout_s=20)
        assert (result.status, result.error) == (status, error)
    assert rig.breaker.failures == [("site:gone-cafe.com", FailureCause.CONNECTION)]
    assert rig.launcher.launches == 0

    open_breaker = Rig()
    open_breaker.breaker.script(KEY, BreakerDecision(allowed=False, state=BreakerState.OPEN))
    result = await open_breaker.renderer.render(URL, timeout_s=20)
    assert result.error == "breaker: open, retry in 0s"
    assert open_breaker.limiter.acquired == []


async def test_navigation_failures() -> None:
    cases = [
        (PlaywrightTimeout("Timeout 17000ms exceeded"), FetchStatus.TIMEOUT, "timeout: navigation"),
        (PlaywrightError("net::ERR_NAME_NOT_RESOLVED at https://x"), FetchStatus.DNS_ERROR, "dns: no such host"),
        (PlaywrightError("net::ERR_CERT_AUTHORITY_INVALID"), FetchStatus.SSL_ERROR, "ssl: certificate verify failed"),
        (PlaywrightError("net::ERR_CERT_COMMON_NAME_INVALID"), FetchStatus.SSL_ERROR, "ssl: hostname mismatch"),
        (PlaywrightError("net::ERR_CONNECTION_REFUSED"), FetchStatus.ERROR, "connect: refused"),
        (PlaywrightError("net::ERR_TOO_MANY_REDIRECTS"), FetchStatus.ERROR, "redirect: too many"),
        (PlaywrightError("Download is starting"), FetchStatus.NON_HTML, "non_html: download"),
        (PlaywrightError("something odd"), FetchStatus.ERROR, "render: navigation failed"),
    ]  # fmt: skip
    for error, status, text in cases:
        rig = Rig(PageScript(goto_error=error))
        result = await rig.renderer.render(URL, timeout_s=20)
        assert (result.status, result.error) == (status, text), text
        assert rig.browser.contexts[0].closed


async def test_redirect_to_private_target_is_unsafe() -> None:
    subrequests = [FakeRequest("https://evil-cafe.com/", "document", navigation=True)]
    rig = Rig(PageScript(subrequests=subrequests, goto_error=PlaywrightError("net::ERR_FAILED")))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (
        FetchStatus.UNSAFE_TARGET,
        "unsafe: redirect to non-public address",
    )
    assert rig.breaker.failures == []


async def test_final_url_is_rechecked() -> None:
    rig = Rig(PageScript(contents=[RENDERED], final_url="https://evil-cafe.com/landing"))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (
        FetchStatus.UNSAFE_TARGET,
        "unsafe: redirect to non-public address",
    )
    blank = Rig(PageScript(contents=[RENDERED], final_url="about:blank"))
    assert (await blank.renderer.render(URL, timeout_s=20)).status is FetchStatus.RENDERED


async def test_status_and_content_outcomes() -> None:
    cases = [
        (FakeResponse(status=500), FetchStatus.ERROR, "http: 500"),
        (FakeResponse(status=404), FetchStatus.ERROR, "http: 404"),
        (FakeResponse(headers={"content-type": "application/pdf"}), FetchStatus.NON_HTML, "non_html: application/pdf"),
        (None, FetchStatus.ERROR, "render: no response"),
    ]  # fmt: skip
    for response, status, error in cases:
        rig = Rig(PageScript(response=response))
        result = await rig.renderer.render(URL, timeout_s=20)
        assert (result.status, result.error) == (status, error)

    download = Rig(PageScript(download=True))
    assert (await download.renderer.render(URL, timeout_s=20)).error == "non_html: download"

    big = Rig(
        PageScript(contents=["<p>" + "x" * 100 + "</p>"]), settings=Settings(fetch_max_bytes=60)
    )
    result = await big.renderer.render(URL, timeout_s=20)
    assert result.status is FetchStatus.TOO_LARGE
    assert result.html == "<p>"
    assert result.error == "too_large: cut at 60 bytes"


async def test_wait_timeouts_are_ignored() -> None:
    script = PageScript(
        contents=[RENDERED],
        idle_error=PlaywrightTimeout("idle"),
        settle_error=PlaywrightTimeout("settle"),
    )
    rig = Rig(script)
    assert (await rig.renderer.render(URL, timeout_s=20)).status is FetchStatus.RENDERED
    short = Rig(PageScript(contents=[RENDERED]))
    await short.renderer.render(URL, timeout_s=1)
    page = short.browser.contexts[0].page
    assert page is not None
    assert not any(c.startswith("function") for c in page.calls)


async def test_browser_unavailable_and_relaunch() -> None:
    failing = Rig(launcher=FakeLauncher([], fail=True))
    first = await failing.renderer.render(URL, timeout_s=20)
    second = await failing.renderer.render(URL, timeout_s=20)
    assert (first.status, first.error) == (FetchStatus.ERROR, "render: browser unavailable")
    assert second.error == "render: browser unavailable"
    assert failing.launcher.launches == 1
    assert failing.breaker.failures == []

    gone = FakeBrowser([PageScript(contents=[RENDERED])])
    fresh = FakeBrowser([PageScript(contents=[RENDERED])])
    rig = Rig(launcher=FakeLauncher([gone, fresh]))
    await rig.renderer.render(URL, timeout_s=20)
    gone.connected = False
    result = await rig.renderer.render(URL, timeout_s=20)
    assert result.status is FetchStatus.RENDERED
    assert rig.launcher.launches == 2
    assert len(fresh.contexts) == 1
    await rig.renderer.aclose()
    assert rig.launcher.closed


async def test_proxy_rules() -> None:
    socks = Proxy(url=SecretStr("socks5://u:p@proxy.corp.net:1080"), scheme="socks5", label="s1")
    rig = Rig(settings=Settings(site_fetch_use_proxy=True), proxies=FakeProxyPool([socks]))
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (
        FetchStatus.ERROR,
        "proxy: socks unsupported by renderer",
    )
    assert rig.limiter.acquired == []

    http_proxy = Proxy(url=SecretStr("http://u:p@proxy.corp.net:3128"), scheme="http", label="h1")
    pool = FakeProxyPool([http_proxy])
    events = [FakeResponse(ip="10.9.9.9", request=FakeRequest(URL, "document"))]
    rig = Rig(
        PageScript(contents=[RENDERED], events=events),
        settings=Settings(site_fetch_use_proxy=True),
        proxies=pool,
    )
    result = await rig.renderer.render(URL, timeout_s=20)
    assert result.status is FetchStatus.UNSAFE_TARGET  # a peer that bypassed the egress
    assert rig.egresses[0].upstream == http_proxy  # chained by the egress, Chrome never sees it
    assert rig.browser.contexts[0].options["proxy"]["server"] == "http://127.0.0.1:9"
    clean = Rig(PageScript(contents=[RENDERED]), settings=Settings(site_fetch_use_proxy=True),
                proxies=pool)  # fmt: skip
    assert (await clean.renderer.render(URL, timeout_s=20)).status is FetchStatus.RENDERED
    assert pool.reports == [(http_proxy, True)]

    failing_pool = FakeProxyPool([http_proxy])
    rig = Rig(
        PageScript(goto_error=PlaywrightError("net::ERR_PROXY_CONNECTION_FAILED")),
        settings=Settings(site_fetch_use_proxy=True),
        proxies=failing_pool,
    )
    result = await rig.renderer.render(URL, timeout_s=20)
    assert result.error == "proxy: connect failed"
    assert failing_pool.reports == [(http_proxy, False)]
    assert rig.breaker.failures == []

    upstream_down = FakeProxyPool([http_proxy])
    rig = Rig(
        PageScript(contents=[RENDERED], response=FakeResponse(status=502)),
        settings=Settings(site_fetch_use_proxy=True),
        proxies=upstream_down,
        egress_script={"proxy_failed": True},
    )
    result = await rig.renderer.render(URL, timeout_s=20)
    assert result.error == "proxy: connect failed"
    assert upstream_down.reports == [(http_proxy, False)]

    refused_auth = FakeProxyPool([http_proxy])
    rig = Rig(
        PageScript(goto_error=PlaywrightError("net::ERR_TUNNEL_CONNECTION_FAILED")),
        settings=Settings(site_fetch_use_proxy=True),
        proxies=refused_auth,
        egress_script={"proxy_failed": True, "proxy_error": "proxy: auth required"},
    )
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (FetchStatus.ERROR, "proxy: auth required")
    assert refused_auth.reports == [(http_proxy, False)]
    assert rig.breaker.failures == []


async def test_egress_credentials_go_to_the_context_proxy() -> None:
    rig = Rig(
        PageScript(contents=[RENDERED]),
        egress_script={"url": "http://u%3Ax:p%40ss@127.0.0.1:4321"},
    )
    assert (await rig.renderer.render(URL, timeout_s=20)).status is FetchStatus.RENDERED
    assert rig.browser.contexts[0].options["proxy"] == {
        "server": "http://127.0.0.1:4321",
        "bypass": "<-loopback>",
        "username": "u:x",
        "password": "p@ss",
    }


async def test_egress_refusal_explains_failed_navigation() -> None:
    refusal = EgressRefusal(
        "https://127.0.0.1:9999/", FetchStatus.UNSAFE_TARGET, "unsafe: redirect to port"
    )
    rig = Rig(
        PageScript(goto_error=PlaywrightError("net::ERR_TUNNEL_CONNECTION_FAILED")),
        egress_script={"refusals": [refusal]},
    )
    result = await rig.renderer.render(URL, timeout_s=20)
    assert (result.status, result.error) == (FetchStatus.UNSAFE_TARGET, "unsafe: redirect to port")
    assert rig.breaker.failures == []


async def test_egress_address_is_not_a_private_peer() -> None:
    events = [FakeResponse(ip="127.0.0.1", request=FakeRequest(URL, "document"))]
    rig = Rig(PageScript(contents=[RENDERED], events=events))
    assert (await rig.renderer.render(URL, timeout_s=20)).status is FetchStatus.RENDERED
