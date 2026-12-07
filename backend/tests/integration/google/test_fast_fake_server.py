"""FastCollector over real ``httpx`` against the local fake Google server (no internet)."""

from collections.abc import AsyncIterator

import pytest

from leadatlas.domain import BlockKind, CollectResult
from leadatlas.maps.fast import FastCollector
from leadatlas.maps.transport import HttpxTransport, fixed_user_agent
from leadatlas.maps.tuning import MapsTuning
from tests.fakes.google_server import (
    CAPTCHA_HTML,
    SORRY_PATH,
    UNUSUAL_TRAFFIC_HTML,
    FakeGoogleServer,
    PagedSearch,
    Reply,
    SeenRequest,
    consent_html,
    empty_body,
    html,
    redirect,
)
from tests.unit.maps.collector_support import CENTER, CHROME_UA, Rig, make_query, make_rig


@pytest.fixture
async def server() -> AsyncIterator[FakeGoogleServer]:
    async with FakeGoogleServer(PagedSearch(total=145, center=CENTER)) as fake:
        yield fake


async def _collect(
    server: FakeGoogleServer, rig: Rig | None = None, **query: object
) -> tuple[CollectResult, Rig]:
    rig = rig or make_rig()
    transport = HttpxTransport(fixed_user_agent(CHROME_UA), max_body_chars=8_000_000)
    try:
        collector = FastCollector(rig.deps, transport, origin=server.origin)
        result = await collector.collect(make_query(**query))
    finally:
        await transport.aclose()
    return result, rig


async def test_pages_to_the_natural_end(server: FakeGoogleServer) -> None:
    result, rig = await _collect(server, country_code="US")
    assert len(result.places) == 145
    assert result.pages_fetched == 8  # offsets 0..140; the short page ends it
    assert result.saturated  # 145 >= threshold 100 on a natural end
    assert rig.limiter.count("google.search") == 7
    offsets = [r.offset for r in server.requests]
    assert offsets == [0, 20, 40, 60, 80, 100, 120, 140]
    first = server.requests[0]
    assert first.path == "/search"
    assert first.headers["user-agent"] == CHROME_UA
    assert (first.query["tbm"], first.query["hl"], first.query["gl"]) == ("map", "en", "us")
    assert all("cookie" not in r.headers for r in server.requests)


async def test_short_batch_below_threshold() -> None:
    async with FakeGoogleServer(PagedSearch(total=27, center=CENTER)) as fake:
        result, _ = await _collect(fake)
    assert len(result.places) == 27
    assert not result.saturated


async def test_page_cap(server: FakeGoogleServer) -> None:
    result, _ = await _collect(server, rig=make_rig(MapsTuning(fast_max_pages=3)))
    assert result.pages_fetched == 3
    assert result.saturated


async def test_cookies_are_never_sent_back(server: FakeGoogleServer) -> None:
    with_cookie = Reply(
        body=PagedSearch(total=60)(server_request_stub()).body,
        headers=(("content-type", "application/json"), ("set-cookie", "NID=abc; Path=/")),
    )
    server.script(with_cookie)
    await _collect(server)
    assert len(server.requests) > 1
    assert all("cookie" not in r.headers for r in server.requests)


def server_request_stub() -> SeenRequest:
    """A page-0 request, to build the first reply by hand."""
    return SeenRequest("/search", {"pb": "!7i20"}, {})


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        (Reply(429, "slow down"), BlockKind.HTTP_429),
        (html(UNUSUAL_TRAFFIC_HTML), BlockKind.UNUSUAL_TRAFFIC),
        (html(CAPTCHA_HTML), BlockKind.CAPTCHA),
        (redirect(SORRY_PATH), BlockKind.UNUSUAL_TRAFFIC),
        (redirect("https://consent.google.com/ml?continue=x"), BlockKind.CONSENT_WALL),
        (html(consent_html(["Accept all", "Reject all"])), BlockKind.CONSENT_WALL),
        (Reply(403, "no"), BlockKind.HTTP_403),
    ],
)
async def test_block_on_second_page(
    server: FakeGoogleServer, reply: Reply, kind: BlockKind
) -> None:
    first = PagedSearch(total=145, center=CENTER)
    server.behaviour = first
    server.script(first(server_request_stub()), reply)
    result, _ = await _collect(server)
    assert result.block is not None
    assert result.block.kind is kind
    assert len(result.places) == 20
    assert not result.saturated


async def test_empty_result(server: FakeGoogleServer) -> None:
    server.script(Reply(body=empty_body()))
    result, _ = await _collect(server)
    assert result.block is None
    assert result.places == ()
    assert "empty_cell" in result.warnings


async def test_5xx_retried_then_served(server: FakeGoogleServer) -> None:
    server.script(Reply(503, "busy"))
    result, rig = await _collect(server)
    assert result.block is None
    assert len(result.places) == 145
    assert rig.clock.sleeps[0] == pytest.approx(2.0, rel=0.25)


async def test_same_site_redirect_is_followed(server: FakeGoogleServer) -> None:
    server.script(redirect("/search?hop=1"))
    result, _ = await _collect(server, rig=make_rig(MapsTuning(fast_max_pages=1)))
    assert result.block is None
    assert server.requests[1].query == {"hop": "1"}
