"""``site_fetch_gateway``: every website request goes to one configured gateway.

The setting exists for the offline tests and for an operator who routes all website traffic
through one egress gateway. While it is set the connection target is the gateway and nothing
else: no name is resolved and the public-address rule does not run, the URL's own host and port
live on in the ``Host`` header only, and the renderer fails closed.
"""

import httpx
import pytest

from leadatlas.domain import FetchStatus, Settings
from tests.unit.enrich.fetch.browser_fakes import PageScript
from tests.unit.enrich.fetch.helpers import FakeResolver, Harness, html_response
from tests.unit.enrich.fetch.test_renderer import RENDERED, Rig
from tests.unit.enrich.fetch.test_renderer import URL as RENDER_URL

GATEWAY = "127.0.0.1:8080"
"""Loopback, which no URL host may ever be: a gateway may."""
PAGE = "http://example.com:8080/page?x=1"
GATEWAY_ERROR = "render: site_fetch_gateway is set"


def page(request: httpx.Request) -> httpx.Response:
    return html_response(f"<html>{request.headers['host']}</html>")


def gateway(handler: object, **kwargs: object) -> Harness:
    return Harness(handler, settings=Settings(site_fetch_gateway=GATEWAY), **kwargs)  # type: ignore[arg-type]


async def test_request_is_sent_to_the_gateway_with_the_urls_own_host_header() -> None:
    harness = gateway(page)
    result = await harness.fetcher.fetch(PAGE, timeout_s=5, max_bytes=10_000)
    (request,) = harness.requests
    assert str(request.url) == "http://127.0.0.1:8080/page?x=1"
    assert request.headers["host"] == "example.com:8080"
    assert (result.status, result.url, result.final_url) == (FetchStatus.HTTP, PAGE, PAGE)
    assert result.html == "<html>example.com:8080</html>"
    assert harness.breaker.successes == ["site:example.com"]  # the URL's host, not the gateway
    await harness.fetcher.aclose()


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:8443/x",
        "http://example.com/",
        "http://example.com:80/x",
        "http://[::1]:8080/x",
        "http://127.0.0.1:8080/x",  # a loopback URL host: normally refused as unsafe
        "http://10.0.0.1/x",  # a private URL host
    ],
)
async def test_nothing_in_the_url_chooses_the_target(url: str) -> None:
    resolver = FakeResolver({}, default=("10.0.0.5",))  # a private answer, never asked for
    harness = gateway(page, resolver=resolver)
    result = await harness.fetcher.fetch(url, timeout_s=5, max_bytes=10_000)
    assert result.status is FetchStatus.HTTP, result.error
    (request,) = harness.requests
    scheme = url.split("://", 1)[0]
    assert (request.url.scheme, request.url.host, request.url.port) == (scheme, "127.0.0.1", 8080)
    assert resolver.calls == []  # nothing was resolved
    await harness.fetcher.aclose()


async def test_redirects_stay_on_the_gateway() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "example.com:8080":
            return html_response("", status=302, location="http://other.example-cafe.com/next")
        return html_response("ok")

    harness = gateway(handler)
    result = await harness.fetcher.fetch(PAGE, timeout_s=5, max_bytes=10_000)
    target = "http://other.example-cafe.com/next"
    assert (result.status, result.final_url) == (FetchStatus.HTTP, target)
    assert [(str(r.url), r.headers["host"]) for r in harness.requests] == [
        ("http://127.0.0.1:8080/page?x=1", "example.com:8080"),
        ("http://127.0.0.1:8080/next", "other.example-cafe.com"),
    ]
    await harness.fetcher.aclose()


async def test_the_url_rules_still_run_before_the_gateway() -> None:
    harness = gateway(page)
    blocked_port = await harness.fetcher.fetch("http://example.com:22/", timeout_s=5, max_bytes=1)
    credentials = await harness.fetcher.fetch("http://u:p@example.com/", timeout_s=5, max_bytes=1)
    assert {blocked_port.status, credentials.status} == {FetchStatus.UNSAFE_TARGET}
    assert harness.requests == []  # refused before anything was sent
    await harness.fetcher.aclose()


async def test_robots_txt_goes_through_the_gateway_too() -> None:
    def robots_answer(request: httpx.Request) -> httpx.Response:
        del request  # the answer is the same for every request
        return html_response("User-agent: *\nAllow: /", content_type="text/plain")

    harness = gateway(robots_answer)
    robots = await harness.fetcher.fetch_text(
        "http://example.com:8080/robots.txt", timeout_s=5, max_bytes=100
    )
    assert (robots.status, robots.html) == (FetchStatus.HTTP, "User-agent: *\nAllow: /")
    assert str(harness.requests[0].url) == "http://127.0.0.1:8080/robots.txt"
    await harness.fetcher.aclose()


async def test_a_failed_gateway_connection_is_a_result_in_our_own_words(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refusing(request: httpx.Request) -> httpx.Response:
        msg = f"cannot connect to {request.url}"  # the driver's text carries the full URL
        raise httpx.ConnectError(msg, request=request)

    harness = gateway(refusing)
    result = await harness.fetcher.fetch(PAGE, timeout_s=5, max_bytes=100)
    assert (result.status, result.error) == (FetchStatus.ERROR, "connect: unreachable")
    assert (result.url, result.final_url) == (PAGE, None)
    assert "cannot connect" not in capsys.readouterr().out + (result.error or "")
    await harness.fetcher.aclose()


async def test_renderer_fails_closed_while_a_gateway_is_set() -> None:
    """Chrome resolves and connects on its own, so it is never started: no gateway could vouch
    for where it went."""
    rig = Rig(_page(), settings=Settings(site_fetch_gateway=GATEWAY))
    result = await rig.renderer.render(RENDER_URL, timeout_s=20)
    assert (result.status, result.error, result.html) == (FetchStatus.ERROR, GATEWAY_ERROR, None)
    assert (rig.launcher.launches, rig.resolver.calls, rig.egresses) == (0, [], [])
    await rig.renderer.aclose()


def _page() -> PageScript:
    return PageScript(contents=["<div id=root></div>", RENDERED])


async def test_without_a_gateway_the_renderer_renders_as_before() -> None:
    rig = Rig(_page())
    assert (await rig.renderer.render(RENDER_URL, timeout_s=20)).status is FetchStatus.RENDERED
    await rig.renderer.aclose()
