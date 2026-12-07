# ruff: noqa: ARG001 - fakes mirror real signatures
"""IP pinning, DNS rebinding and redirect rules of ``HttpSafeFetcher`` (04 sections 1.3-1.5)."""

from typing import Any

import httpx
import pytest

from leadatlas.domain import FetchStatus, Settings
from leadatlas.enrich.fetch.fetcher import PinningError, check_pinned
from tests.unit.enrich.fetch.helpers import (
    PUBLIC_IP,
    PUBLIC_IP_2,
    FakeResolver,
    Harness,
    html_response,
)

PAGE = "<html><body>ok</body></html>"


async def test_pinned_request_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, Any]] = []
    real_client = httpx.AsyncClient

    def spy(**kwargs: Any) -> httpx.AsyncClient:
        created.append(kwargs)
        return real_client(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", spy)
    harness = Harness(lambda _r: html_response(PAGE))
    result = await harness.fetcher.fetch(
        "https://Shop.Example-Cafe.com/menu?x=1", timeout_s=5, max_bytes=1000
    )
    await harness.fetcher.aclose()

    assert result.status is FetchStatus.HTTP
    assert result.final_url == "https://shop.example-cafe.com/menu?x=1"
    (request,) = harness.requests
    assert request.url.host == PUBLIC_IP
    assert str(request.url) == f"https://{PUBLIC_IP}/menu?x=1"
    assert request.headers["host"] == "shop.example-cafe.com"
    assert request.extensions["sni_hostname"] == "shop.example-cafe.com"
    assert request.headers["user-agent"].startswith("Mozilla/5.0 (compatible; LeadAtlas/")
    assert "referer" not in request.headers
    (kwargs,) = created
    assert kwargs["limits"].max_keepalive_connections == 0
    assert kwargs["trust_env"] is False
    assert kwargs["follow_redirects"] is False
    assert kwargs["http2"] is False
    assert kwargs["verify"] is True


async def test_pinned_request_non_default_port_and_ipv6() -> None:
    resolver = FakeResolver({"shop.example-cafe.com": ("2606:4700::1",)})
    harness = Harness(lambda _r: html_response(PAGE), resolver=resolver)
    await harness.fetcher.fetch("http://shop.example-cafe.com:8080/", timeout_s=5, max_bytes=1000)
    (request,) = harness.requests
    assert str(request.url) == "http://[2606:4700::1]:8080/"
    assert request.headers["host"] == "shop.example-cafe.com:8080"
    assert "sni_hostname" not in request.extensions


def test_check_pinned_refuses_hostnames_and_unvalidated_ips() -> None:
    with pytest.raises(PinningError):
        check_pinned(httpx.Request("GET", "https://shop.example-cafe.com/"), (PUBLIC_IP,))
    with pytest.raises(PinningError):
        check_pinned(httpx.Request("GET", "https://10.0.0.1/"), (PUBLIC_IP,))
    check_pinned(httpx.Request("GET", f"https://{PUBLIC_IP}/"), (PUBLIC_IP,))


async def test_dns_rebinding_resolver_called_once_per_hop() -> None:
    resolver = FakeResolver({"shop.example-cafe.com": [(PUBLIC_IP,), ("127.0.0.1",)]})
    harness = Harness(lambda _r: html_response(PAGE), resolver=resolver)
    first = await harness.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert first.status is FetchStatus.HTTP
    assert resolver.calls == ["shop.example-cafe.com"]
    assert harness.requests[0].url.host == PUBLIC_IP

    def redirect_then_page(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/":
            return httpx.Response(302, headers={"location": "/next"})
        return html_response(PAGE)

    resolver = FakeResolver({"shop.example-cafe.com": [(PUBLIC_IP,), ("127.0.0.1",)]})
    harness = Harness(redirect_then_page, resolver=resolver)
    result = await harness.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert resolver.calls == ["shop.example-cafe.com", "shop.example-cafe.com"]
    assert (result.status, result.error) == (
        FetchStatus.UNSAFE_TARGET,
        "unsafe: redirect to non-public address",
    )
    assert [r.url.host for r in harness.requests] == [PUBLIC_IP]


@pytest.mark.parametrize(
    ("location", "error"),
    [
        ("http://10.0.0.5/", "unsafe: redirect to non-public address"),
        ("http://localhost/admin", "unsafe: redirect to host"),
        ("http://metadata.evil-cafe.com/latest", "unsafe: redirect to non-public address"),
        ("ftp://files.example-cafe.com/", "unsafe: redirect to scheme"),
        ("http://shop.example-cafe.com:22/", "unsafe: redirect to port"),
    ],
)
async def test_redirect_to_private_ip_is_unsafe(location: str, error: str) -> None:
    resolver = FakeResolver({"metadata.evil-cafe.com": ("169.254.169.254",)}, default=(PUBLIC_IP,))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": location})

    harness = Harness(handler, resolver=resolver)
    result = await harness.fetcher.fetch(
        "http://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert (result.status, result.error) == (FetchStatus.UNSAFE_TARGET, error)
    assert len(harness.requests) == 1
    assert harness.breaker.successes == ["site:example-cafe.com"]
    assert harness.breaker.failures == []


def _chain(count: int) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        step = int(request.url.path.strip("/") or 0)
        if step < count:
            return httpx.Response(301, headers={"location": f"/{step + 1}"})
        return html_response(PAGE)

    return handler


async def test_redirect_rules_cap() -> None:
    ok = Harness(_chain(5))
    result = await ok.fetcher.fetch("http://shop.example-cafe.com/", timeout_s=5, max_bytes=1000)
    assert result.status is FetchStatus.HTTP
    assert result.final_url == "http://shop.example-cafe.com/5"
    assert len(ok.resolver.calls) == 6  # re-resolved and re-validated on every hop
    assert ok.limiter.count("site:example-cafe.com") == 6
    assert ok.records() == 6

    too_many = Harness(_chain(6))
    result = await too_many.fetcher.fetch(
        "http://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert (result.status, result.error) == (FetchStatus.ERROR, "redirect: too many")
    assert len(too_many.requests) == 6
    assert too_many.records() == 6


async def test_redirect_rules_downgrade_loop_missing_location() -> None:
    downgrade = Harness(
        lambda _r: httpx.Response(302, headers={"location": "http://shop.example-cafe.com/"})
    )
    result = await downgrade.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert (result.status, result.error) == (FetchStatus.ERROR, "redirect: https downgrade")
    assert downgrade.breaker.successes == ["site:example-cafe.com"]

    loop = Harness(lambda _r: httpx.Response(302, headers={"location": "/"}))
    result = await loop.fetcher.fetch("https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000)
    assert (result.status, result.error) == (FetchStatus.ERROR, "redirect: loop")
    assert result.final_url == "https://shop.example-cafe.com/"
    assert result.http_status == 302

    missing = Harness(lambda _r: httpx.Response(302))
    result = await missing.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert (result.status, result.error) == (FetchStatus.ERROR, "redirect: no location")
    assert missing.records() == 1


async def test_redirect_rules_cookie_replay_same_host_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        if host == "shop.example-cafe.com" and "session=abc" not in request.headers.get(
            "cookie", ""
        ):
            return httpx.Response(
                302, headers={"location": "/", "set-cookie": "session=abc; Path=/; HttpOnly"}
            )
        if host == "shop.example-cafe.com":
            return httpx.Response(302, headers={"location": "https://www.other-cafe.com/"})
        return html_response(PAGE)

    harness = Harness(handler)
    result = await harness.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert result.status is FetchStatus.HTTP
    cookies = [r.headers.get("cookie") for r in harness.requests]
    assert cookies == [None, "session=abc", None]
    assert result.final_url == "https://www.other-cafe.com/"
    keys = harness.limiter.acquired
    assert keys == ["site:example-cafe.com", "site:example-cafe.com", "site:other-cafe.com"]


async def test_cookie_jar_is_capped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        step = int(request.url.path.strip("/") or 0)
        if step < 3:
            cookies = [("set-cookie", f"c{step}_{i}=v") for i in range(12)]
            return httpx.Response(302, headers=[("location", f"/{step + 1}"), *cookies])
        return html_response(PAGE)

    harness = Harness(handler)
    await harness.fetcher.fetch("https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000)
    last_cookie = harness.requests[-1].headers["cookie"]
    assert last_cookie.count("=") == 20


async def test_second_address_tried_after_connect_failure() -> None:
    resolver = FakeResolver({"shop.example-cafe.com": (PUBLIC_IP, PUBLIC_IP_2)})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == PUBLIC_IP:
            raise httpx.ConnectError("[Errno 61] Connection refused")
        return html_response(PAGE)

    harness = Harness(handler, resolver=resolver)
    result = await harness.fetcher.fetch(
        "https://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert result.status is FetchStatus.HTTP
    assert [r.url.host for r in harness.requests] == [PUBLIC_IP, PUBLIC_IP_2]
    assert harness.breaker.successes == ["site:example-cafe.com"]


async def test_breaker_key_for_ip_literal_host() -> None:
    harness = Harness(lambda _r: html_response(PAGE))
    await harness.fetcher.fetch(f"http://{PUBLIC_IP}/", timeout_s=5, max_bytes=1000)
    assert harness.limiter.acquired == [f"site:{PUBLIC_IP}"]
    assert harness.resolver.calls == []


async def test_redirect_settings_cap_zero() -> None:
    harness = Harness(_chain(1), settings=Settings(fetch_max_redirects=0))
    result = await harness.fetcher.fetch(
        "http://shop.example-cafe.com/", timeout_s=5, max_bytes=1000
    )
    assert result.error == "redirect: too many"
