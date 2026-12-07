"""Regression tests from the T1.3 security review: bombs, odd redirects, parser limits, proxies."""

import json
import time
import tracemalloc
import zlib
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from pydantic import SecretStr

from leadatlas.domain import FailureCause, FetchStatus, Proxy, Settings
from leadatlas.enrich.fetch.decode import decode_html
from leadatlas.enrich.fetch.htmlinfo import scan_html
from tests.fakes import FakeProxyPool
from tests.unit.enrich.fetch.helpers import Harness, html_response

URL = "https://shop.example-cafe.com/"
KEY = "site:example-cafe.com"


def _gzip_stream(chunks: int, chunk: bytes = b"\0" * (1 << 20)) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, 31)
    parts = [compressor.compress(b"<html><body>")]
    parts += [compressor.compress(chunk) for _ in range(chunks)]
    parts.append(compressor.flush())
    return b"".join(parts)


def _gzip(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, 31)
    return compressor.compress(data) + compressor.flush()


class _Wire(httpx.AsyncByteStream):
    """A body that arrives as raw wire bytes (never pre-read or pre-decoded by httpx)."""

    def __init__(self, body: bytes, chunk: int = 16_384) -> None:
        self._body = body
        self._chunk = chunk

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for start in range(0, len(self._body), self._chunk):
            yield self._body[start : start + self._chunk]


def _serve(response: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_request: httpx.Request) -> httpx.Response:
        return response

    return handler


def _encoded(body: bytes, encoding: str) -> httpx.Response:
    headers = {"content-type": "text/html", "content-encoding": encoding}
    return httpx.Response(200, headers=headers, stream=_Wire(body))


async def test_compression_bomb_memory_is_bounded() -> None:
    bomb = _gzip_stream(200)  # 200 MiB expanded, about 200 KB on the wire
    harness = Harness(lambda _r: _encoded(bomb, "gzip"))
    tracemalloc.start()
    result = await harness.fetcher.fetch(URL, timeout_s=30, max_bytes=2_000_000)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert result.status is FetchStatus.TOO_LARGE
    assert peak < 40 * 2**20  # never anywhere near the expanded size


async def test_stacked_and_unknown_encodings_are_refused() -> None:
    inner = _gzip_stream(50)
    for encoding, body in [("gzip, gzip", _gzip(inner)), ("br", b"x"), ("zstd", b"x")]:
        harness = Harness(_serve(_encoded(body, encoding)))
        result = await harness.fetcher.fetch(URL, timeout_s=30, max_bytes=2_000_000)
        assert (result.status, result.error) == (
            FetchStatus.ERROR,
            "http: unsupported content encoding",
        )
        assert harness.breaker.failures == [(KEY, FailureCause.OTHER)]
    two_headers = Harness(
        lambda _r: httpx.Response(
            200,
            headers=[
                ("content-type", "text/html"),
                ("content-encoding", "gzip"),
                ("content-encoding", "gzip"),
            ],
            stream=_Wire(b"x"),
        )
    )
    result = await two_headers.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert result.error == "http: unsupported content encoding"
    assert two_headers.requests[0].headers["accept-encoding"] == "gzip, deflate"


async def test_supported_encodings_decode() -> None:
    page = b"<html><body>" + b"<p>bread</p>" * 50 + b"</body></html>"
    raw_deflate = zlib.compressobj(9, zlib.DEFLATED, -15)
    cases = {
        "gzip": _gzip(page),
        "x-gzip": _gzip(page),
        "deflate": zlib.compress(page),
        "Deflate": raw_deflate.compress(page) + raw_deflate.flush(),
        "identity": page,
    }
    for encoding, body in cases.items():
        harness = Harness(_serve(_encoded(body, encoding)))
        result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=100_000)
        assert (result.status, result.html) == (FetchStatus.HTTP, page.decode()), encoding
    members = Harness(lambda _r: _encoded(_gzip(page[:30]) + _gzip(page[30:]), "gzip"))
    assert (await members.fetcher.fetch(URL, timeout_s=5, max_bytes=100_000)).html == page.decode()
    broken = Harness(lambda _r: _encoded(b"not gzip at all", "gzip"))
    result = await broken.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.ERROR, "http: protocol error")


@pytest.mark.parametrize(
    "location",
    [
        "javascript:alert(1)", "https:foo", "http:", "//", "///etc/passwd", "mailto:a@b.com",
        "data:text/html,hi", "http://[::1", "http://exa mple.com/", "http://a.com:99999/",
        "\x00http://x.com/", "http://xn--/", "https://" + "a" * 3000, "%", "http://@/",
        "http://例え.テスト/", "\\\\evil.com\\x", "ftp://x.com/", "http://[fe80::1%25eth0]/",
    ],
)  # fmt: skip
async def test_odd_locations_never_raise(location: str) -> None:
    harness = Harness(_serve(httpx.Response(302, headers=[(b"location", location.encode())])))
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert result.status in {FetchStatus.UNSAFE_TARGET, FetchStatus.ERROR}
    assert result.error is not None
    assert result.error.split(":", 1)[0] in {"unsafe", "redirect", "url", "dns", "http"}
    assert len(harness.requests) <= 2


async def test_unparsable_location_is_a_redirect_error() -> None:
    harness = Harness(lambda _r: httpx.Response(302, headers={"location": "javascript:alert(1)"}))
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.ERROR, "redirect: invalid location")
    assert harness.breaker.successes == [KEY]
    assert len(harness.requests) == 1


async def test_location_with_foreign_scheme_is_unsafe() -> None:
    harness = Harness(
        lambda _r: httpx.Response(302, headers={"location": "ftp://x.example-cafe.com/"})
    )
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (
        FetchStatus.UNSAFE_TARGET,
        "unsafe: redirect to scheme",
    )


def test_deep_jsonld_is_ignored() -> None:
    html = '<script type="application/ld+json">' + "[" * 199_000 + "</script><p>text</p>"
    info = scan_html(html)
    assert info.jsonld_names == []
    assert info.text == "text"
    ok = (
        '<script type="application/ld+json">'
        + json.dumps({"a": [[[{"name": "Deep"}]]]})
        + "</script>"
    )
    assert scan_html(ok).jsonld_names == ["Deep"]


def test_end_tags_cost_is_linear() -> None:
    html = "<div>" * 256 + "</x>" * 540_000
    started = time.perf_counter()
    scan_html(html)
    assert time.perf_counter() - started < 1.0
    nested = "<div><span><p>" * 80 + "</div>" * 80 + "<a href='/x'>x</a>"
    assert [a.href for a in scan_html(nested).anchors] == ["/x"]


@pytest.mark.parametrize(
    "charset",
    ["idna", "punycode", "zlib", "rot13", "base64", "unicode_escape", "utf-7", "uu", "hex"],
)
def test_odd_charsets_never_raise(charset: str) -> None:
    body = b"<p>Caf\xe9 au lait, cr\xeape \x80 3,50</p>" * 5
    assert "Caf\N{LATIN SMALL LETTER E WITH ACUTE}" in decode_html(
        body, f"text/html; charset={charset}"
    )
    meta = b'<meta charset="' + charset.encode() + b'">' + body
    assert "Caf\N{LATIN SMALL LETTER E WITH ACUTE}" in decode_html(meta, None)


async def test_empty_body_without_content_type_is_http() -> None:
    harness = Harness(lambda _r: httpx.Response(200, content=b""))
    result = await harness.fetcher.fetch(URL, timeout_s=5, max_bytes=1000)
    assert (result.status, result.html, result.error) == (FetchStatus.HTTP, "", None)


@pytest.mark.parametrize(
    ("status", "error"),
    [(407, "proxy: auth required"), (502, "proxy: connect failed"), (503, "proxy: connect failed")],
)
async def test_forward_proxy_answers_are_proxy_failures(status: int, error: str) -> None:
    proxy = Proxy(url=SecretStr("http://proxy.corp.net:3128"), scheme="http", label="p1")
    pool = FakeProxyPool([proxy])
    harness = Harness(
        lambda _r: html_response("<h1>proxy</h1>", status),
        settings=Settings(site_fetch_use_proxy=True),
        proxies=pool,
    )
    result = await harness.fetcher.fetch(
        "http://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert (result.status, result.error) == (FetchStatus.ERROR, error)
    assert harness.records() == 0
    assert pool.reports == [(proxy, False)]


async def test_exhausted_budget_records_nothing() -> None:
    harness = Harness(lambda _r: html_response("<p>x</p>"))
    result = await harness.fetcher.fetch(URL, timeout_s=0, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.TIMEOUT, "timeout: total")
    assert harness.records() == 0
    assert harness.requests == []


async def test_hop_check_refuses_redirect_before_sending() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "shop.example-cafe.com":
            return httpx.Response(301, headers={"location": "https://www.example-cafe.com/"})
        return html_response("<p>www</p>")

    asked: list[str] = []

    async def deny(url: str) -> str | None:
        asked.append(url)
        return "robots: disallowed"

    harness = Harness(handler)
    result = await harness.fetcher.fetch_guarded(URL, timeout_s=5, max_bytes=1000, hop_check=deny)
    assert (result.status, result.error) == (FetchStatus.ERROR, "robots: disallowed")
    assert asked == ["https://www.example-cafe.com/"]
    assert len(harness.requests) == 1

    async def allow(_url: str) -> str | None:
        return None

    result = await harness.fetcher.fetch_guarded(URL, timeout_s=5, max_bytes=1000, hop_check=allow)
    assert result.status is FetchStatus.HTTP
