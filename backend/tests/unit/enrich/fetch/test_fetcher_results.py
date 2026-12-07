# ruff: noqa: ARG001, E501 - fakes mirror real signatures; long rows in fmt-skipped test tables
"""Result and breaker mapping, body handling and budgets of ``HttpSafeFetcher`` (04 1.4-1.8)."""

import asyncio
import gzip
import ssl
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from leadatlas.domain import BreakerDecision, BreakerState, FailureCause, FetchStatus
from tests.fakes import FakeRateLimiter
from tests.unit.enrich.fetch.helpers import (
    FakeResolver,
    Harness,
    fixture_text,
    html_response,
)

URL = "https://shop.example-cafe.com/"
KEY = "site:example-cafe.com"
PAGE = "<html><body>" + "<p>Fresh bread and coffee every morning.</p>" * 40 + "</body></html>"


def _raise(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_request: httpx.Request) -> httpx.Response:
        exc.__context__ = None  # the instance is shared by parametrised runs; keep __cause__
        exc.__traceback__ = None
        raise exc

    return handler


def _ssl_error(message: str, code: int | None = None) -> httpx.ConnectError:
    cause: ssl.SSLError = ssl.SSLError(1, message)
    if code is not None:
        verify = ssl.SSLCertVerificationError(1, message)
        verify.verify_code = code
        verify.verify_message = message
        cause = verify
    error = httpx.ConnectError("tls failed")
    error.__cause__ = cause
    return error


FAILURES = [
    (_raise(httpx.ConnectError("[Errno 61] Connection refused")), FetchStatus.ERROR, "connect: refused", FailureCause.CONNECTION),
    (_raise(httpx.ConnectError("Connection reset by peer")), FetchStatus.ERROR, "connect: reset", FailureCause.CONNECTION),
    (_raise(httpx.ConnectError("No route to host")), FetchStatus.ERROR, "connect: unreachable", FailureCause.CONNECTION),
    (_raise(_ssl_error("certificate verify failed: unable to get local issuer", 20)), FetchStatus.SSL_ERROR, "ssl: certificate verify failed", FailureCause.OTHER),
    (_raise(_ssl_error("Hostname mismatch, certificate is not valid", 62)), FetchStatus.SSL_ERROR, "ssl: hostname mismatch", FailureCause.OTHER),
    (_raise(_ssl_error("wrong version number")), FetchStatus.SSL_ERROR, "ssl: handshake failed", FailureCause.OTHER),
    (_raise(httpx.ConnectTimeout("connect timed out")), FetchStatus.TIMEOUT, "timeout: connect", FailureCause.TIMEOUT),
    (_raise(httpx.ReadTimeout("read timed out")), FetchStatus.TIMEOUT, "timeout: read", FailureCause.TIMEOUT),
    (_raise(httpx.RemoteProtocolError("bad status line")), FetchStatus.ERROR, "http: protocol error", FailureCause.OTHER),
    (_raise(httpx.DecodingError("bad gzip")), FetchStatus.ERROR, "http: protocol error", FailureCause.OTHER),
    (_raise(ConnectionResetError("reset")), FetchStatus.ERROR, "connect: reset", FailureCause.CONNECTION),
    (lambda _r: httpx.Response(429), FetchStatus.BLOCKED, "blocked: http 429", FailureCause.HTTP_429),
    (lambda _r: httpx.Response(403), FetchStatus.BLOCKED, "blocked: http 403", FailureCause.HTTP_403),
    (lambda _r: html_response(fixture_text("wall_cloudflare.html"), 503), FetchStatus.BLOCKED, "blocked: cloudflare challenge", FailureCause.BOT_WALL),
    (lambda _r: html_response(fixture_text("wall_datadome.html"), 200), FetchStatus.BLOCKED, "blocked: datadome challenge", FailureCause.BOT_WALL),
    (lambda _r: html_response("<title>Captcha</title> g-recaptcha", 503), FetchStatus.BLOCKED, "blocked: generic challenge", FailureCause.CAPTCHA),
    (lambda _r: httpx.Response(500), FetchStatus.ERROR, "http: 500", FailureCause.HTTP_5XX),
    (lambda _r: httpx.Response(503, text="maintenance"), FetchStatus.ERROR, "http: 503", FailureCause.HTTP_5XX),
]  # fmt: skip


@pytest.mark.parametrize(("handler", "status", "error", "cause"), FAILURES)
async def test_failure_mapping_failures(
    handler: Callable[[httpx.Request], httpx.Response],
    status: FetchStatus,
    error: str,
    cause: FailureCause,
) -> None:
    harness = Harness(handler)
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=100_000)
    assert (result.status, result.error) == (status, error)
    assert harness.breaker.failures == [(KEY, cause)]
    assert harness.breaker.successes == []
    assert result.html is None


SUCCESSES = [
    (lambda _r: httpx.Response(404), FetchStatus.ERROR, "http: 404"),
    (lambda _r: httpx.Response(410), FetchStatus.ERROR, "http: 410"),
    (lambda _r: httpx.Response(401), FetchStatus.ERROR, "http: 401"),
    (lambda _r: httpx.Response(304), FetchStatus.ERROR, "http: 304"),
    (lambda _r: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF"), FetchStatus.NON_HTML, "non_html: application/pdf"),
    (lambda _r: html_response(PAGE), FetchStatus.HTTP, None),
    (lambda _r: html_response(PAGE * 3), FetchStatus.TOO_LARGE, "too_large: cut at 5000 bytes"),
]  # fmt: skip


@pytest.mark.parametrize(("handler", "status", "error"), SUCCESSES)
async def test_failure_mapping_successes(
    handler: Callable[[httpx.Request], httpx.Response], status: FetchStatus, error: str | None
) -> None:
    harness = Harness(handler)
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=5_000)
    assert (result.status, result.error) == (status, error)
    assert harness.breaker.successes == [KEY]
    assert harness.breaker.failures == []
    assert result.http_status is not None


async def test_failure_mapping_without_request() -> None:
    harness = Harness(lambda _r: html_response(PAGE))
    for url, status, error in [
        ("ftp://shop.example-cafe.com/", FetchStatus.UNSAFE_TARGET, "unsafe: scheme"),
        ("", FetchStatus.ERROR, "url: invalid"),
    ]:
        result = await harness.fetcher.fetch(url, timeout_s=5, max_bytes=1000)
        assert (result.status, result.error, result.elapsed_ms) == (status, error, 0)
    assert harness.breaker.allow_calls == []
    assert harness.limiter.acquired == []

    unsafe = Harness(
        lambda _r: html_response(PAGE), resolver=FakeResolver({}, default=("10.1.2.3",))
    )
    result = await unsafe.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (
        FetchStatus.UNSAFE_TARGET,
        "unsafe: non-public address",
    )
    assert unsafe.records() == 0
    assert unsafe.requests == []


@pytest.mark.parametrize(
    ("resolver", "error"),
    [
        (FakeResolver({}), "dns: no such host"),
        (FakeResolver({}, timeouts={"shop.example-cafe.com"}), "dns: timeout"),
        (FakeResolver({}, failures={"shop.example-cafe.com"}), "dns: failed"),
    ],
)
async def test_failure_mapping_dns(resolver: FakeResolver, error: str) -> None:
    harness = Harness(lambda _r: html_response(PAGE), resolver=resolver)
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.DNS_ERROR, error)
    assert harness.breaker.failures == [(KEY, FailureCause.CONNECTION)]
    assert result.final_url is None


async def test_failure_mapping_breaker_open() -> None:
    harness = Harness(lambda _r: html_response(PAGE))
    harness.breaker.script(
        KEY, BreakerDecision(allowed=False, state=BreakerState.OPEN, retry_after_s=29.2)
    )
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.ERROR, "breaker: open, retry in 30s")
    assert harness.records() == 0
    assert harness.limiter.acquired == []
    assert harness.requests == []


async def test_total_timeout() -> None:
    async def slow(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return html_response(PAGE)

    harness = Harness(lambda _r: html_response(PAGE))
    harness.fetcher._transport = httpx.MockTransport(slow)  # swap in an async handler
    result = await harness.fetcher.fetch(URL, timeout_s=0.05, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.TIMEOUT, "timeout: total")
    assert harness.breaker.failures == [(KEY, FailureCause.TIMEOUT)]


async def test_total_budget_spans_hops() -> None:
    harness: Harness

    def handler(request: httpx.Request) -> httpx.Response:
        harness.clock.advance(3)
        if request.url.path == "/":
            return httpx.Response(302, headers={"location": "/next"})
        return html_response(PAGE)

    harness = Harness(handler)
    result = await harness.fetcher.fetch(URL, timeout_s=3, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.TIMEOUT, "timeout: total")
    assert result.elapsed_ms == 3000
    assert harness.breaker.successes == [KEY]
    assert harness.breaker.failures == []  # the second hop was never sent: nothing recorded
    assert len(harness.requests) == 1


async def test_limiter_wait_not_charged_to_timeout() -> None:
    harness = Harness(lambda _r: html_response(PAGE))
    harness.fetcher._gate._limiter = FakeRateLimiter(harness.clock, wait_s=100)
    result = await harness.fetcher.fetch(URL, timeout_s=2, max_bytes=100_000)
    assert result.status is FetchStatus.HTTP
    assert result.elapsed_ms == 0
    assert harness.clock.sleeps == [100]


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.served = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            self.served += 1
            yield chunk


async def test_byte_cap_streaming() -> None:
    stream = _Chunks([b"<html><body>", b"<p>abc</p><p>de", b"f</p>" * 50, b"<p>never read</p>"])
    harness = Harness(
        lambda _r: httpx.Response(200, headers={"content-type": "text/html"}, stream=stream)
    )
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=40)
    assert result.status is FetchStatus.TOO_LARGE
    assert result.error == "too_large: cut at 40 bytes"
    assert result.html == "<html><body><p>abc</p><p>def</p>f</p>"
    assert stream.served == 3

    bomb = gzip.compress(b"<html><body>" + b"<p>zero</p>" * 200_000)
    harness = Harness(
        lambda _r: httpx.Response(
            200, headers={"content-type": "text/html", "content-encoding": "gzip"}, content=bomb
        )
    )
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=10_000)
    assert len(bomb) < 10_000
    assert result.status is FetchStatus.TOO_LARGE
    assert result.html is not None
    assert len(result.html) <= 10_000
    assert result.html.endswith("</p>")


def _typed(ctype: str, stream: httpx.AsyncByteStream) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": ctype}, stream=stream)

    return handler


async def test_content_type_gate() -> None:
    for ctype in ("application/pdf", "image/png", "IMAGE/JPEG; q=1"):
        stream = _Chunks([b"%PDF-1.7 binary"] * 3)
        harness = Harness(_typed(ctype, stream))
        result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
        assert result.status is FetchStatus.NON_HTML
        assert result.error == f"non_html: {ctype.split(';')[0].lower()}"
        assert stream.served == 0
        assert result.html is None

    sniffed = Harness(
        lambda _r: httpx.Response(200, content=b"\xef\xbb\xbf  <!DOCTYPE html><html>hi</html>")
    )
    result = await sniffed.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.html) == (FetchStatus.HTTP, "  <!DOCTYPE html><html>hi</html>")

    long_sniff = Harness(
        lambda _r: httpx.Response(200, stream=_Chunks([b"<html>" + b"x" * 600, b"</html>"]))
    )
    result = await long_sniff.fetcher.fetch(URL, timeout_s=5, max_bytes=10_000)
    assert result.status is FetchStatus.HTTP

    binary = Harness(lambda _r: httpx.Response(200, stream=_Chunks([b"\x89PNG" + b"\x00" * 600])))
    result = await binary.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.NON_HTML, "non_html: unknown")

    short_binary = Harness(lambda _r: httpx.Response(200, content=b"GIF89a"))
    result = await short_binary.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert result.status is FetchStatus.NON_HTML

    xhtml = Harness(
        lambda _r: httpx.Response(
            200, headers={"content-type": "application/xhtml+xml"}, content=b"<html/>"
        )
    )
    assert (await xhtml.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)).status is FetchStatus.HTTP


async def test_empty_body_is_http() -> None:
    harness = Harness(lambda _r: html_response(""))
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.html, result.error) == (FetchStatus.HTTP, "", None)


async def test_kept_headers_and_fetch_text() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers=[
                ("content-type", "text/plain"),
                ("server", "nginx"),
                ("set-cookie", "sessionid=secret-value; Path=/"),
                ("x-secret-token", "abc"),
            ],
            content=b"User-agent: *\nDisallow: /private\n",
        )

    harness = Harness(handler)
    text = await harness.fetcher.fetch_text(URL + "robots.txt", timeout_s=5, max_bytes=1000)
    assert text.status is FetchStatus.HTTP
    assert text.html == "User-agent: *\nDisallow: /private\n"
    assert text.headers == (("server", "nginx"), ("set-cookie", "sessionid"))
    page = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (page.status, page.error) == (FetchStatus.NON_HTML, "non_html: text/plain")


async def test_cookies_never_outlive_a_call() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/html", "set-cookie": "sid=1"}, content=b"<html/>"
        )

    harness = Harness(handler)
    await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    await harness.fetcher.fetch("https://other-cafe.com/", timeout_s=5, max_bytes=1000)
    assert [r.headers.get("cookie") for r in harness.requests] == [None, None]
    await harness.fetcher.aclose()
