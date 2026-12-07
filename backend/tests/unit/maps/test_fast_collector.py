"""FastCollector: paging, stop rules, retries, blocks, saturation (02-maps.md section 3)."""

import json

import httpx
import pytest
from pydantic import SecretStr

from leadatlas.domain import BlockKind, FormatChanged, GeoPoint, PlaceSource, Proxy
from leadatlas.maps.fast import FastCollector
from leadatlas.maps.transport import HttpxTransport, TransportError, fixed_user_agent
from leadatlas.maps.tuning import MapsTuning
from tests.fakes import FakeRng
from tests.fakes.google_server import (
    CAPTCHA_HTML,
    UNUSUAL_TRAFFIC_HTML,
    consent_html,
    search_body,
    synth_records,
)
from tests.unit.maps.collector_support import (
    CHROME_UA,
    Rig,
    ScriptedTransport,
    http_reply,
    make_query,
    make_rig,
    page_reply,
    paged,
)

FAR = GeoPoint(lat=10.0, lng=10.0)


def _collector(rig: Rig, transport: ScriptedTransport) -> FastCollector:
    return FastCollector(rig.deps, transport)


async def test_fast_stops_on_short_page() -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(page_reply(20), page_reply(7, start=20))
    result = await _collector(rig, transport).collect(make_query())
    assert len(result.places) == 27
    assert result.pages_fetched == 2
    assert result.block is None
    assert not result.saturated
    assert all(p.source is PlaceSource.FAST_SEARCH for p in result.places)


async def test_fast_stops_on_empty_page() -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(page_reply(20), page_reply(20, start=20), page_reply(0))
    result = await _collector(rig, transport).collect(make_query())
    assert (len(result.places), result.pages_fetched, len(transport.calls)) == (40, 3, 3)
    assert not result.saturated


async def test_fast_stops_on_no_new_unique() -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(page_reply(20), page_reply(20))
    result = await _collector(rig, transport).collect(make_query())
    assert len(result.places) == 20
    assert len({p.ids.dedup_key() for p in result.places}) == 20
    assert result.pages_fetched == 2


async def test_fast_stops_at_page_cap() -> None:
    rig = make_rig()
    transport = ScriptedTransport(default=paged(1000))
    result = await _collector(rig, transport).collect(make_query())
    assert result.pages_fetched == 10
    assert len(result.places) == 200
    assert result.saturated


async def test_fast_stops_at_max_results() -> None:
    rig = make_rig()
    transport = ScriptedTransport(default=paged(1000))
    result = await _collector(rig, transport).collect(make_query(max_results=30))
    assert result.pages_fetched == 2
    assert len(result.places) == 40  # never trimmed
    assert not result.saturated


async def test_fast_acquires_limiter_per_extra_page() -> None:
    rig = make_rig()
    transport = ScriptedTransport(default=paged(45))
    result = await _collector(rig, transport).collect(make_query())
    assert result.pages_fetched == 3
    assert rig.limiter.count("google.search") == 2


async def test_fast_request_shape() -> None:
    rig = make_rig()
    transport = ScriptedTransport(default=paged(25))
    await _collector(rig, transport).collect(make_query(country_code="US"))
    url, first, _ = transport.calls[0]
    second = transport.calls[1][1]
    assert url == "https://www.google.com/search"
    assert (first["tbm"], first["authuser"], first["hl"], first["gl"]) == ("map", "0", "en", "us")
    assert first["q"] == "coffee shop"
    assert "!7i20" in first["pb"]
    assert "!8i" not in first["pb"]
    assert "!8i20" in second["pb"]


async def test_language_forced_warning() -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(page_reply(3))
    result = await _collector(rig, transport).collect(make_query(language="de"))
    assert transport.calls[0][1]["hl"] == "en"
    assert "language_forced:en" in result.warnings


async def test_language_not_forced_when_setting_off() -> None:
    rig = make_rig(MapsTuning(force_hl_en=False))
    transport = ScriptedTransport().add(page_reply(3))
    result = await _collector(rig, transport).collect(make_query(language="de"))
    assert transport.calls[0][1]["hl"] == "de"
    assert "language_forced:en" not in result.warnings


async def test_fast_retries_transport_then_blocks() -> None:
    rig = make_rig(rng=FakeRng.scripted(uniform=[1.0, 1.0]))
    transport = ScriptedTransport().add(
        page_reply(20), *(TransportError("timeout") for _ in range(3))
    )
    result = await _collector(rig, transport).collect(make_query())
    assert result.block is not None
    assert result.block.kind is BlockKind.TIMEOUT
    assert result.block.target == "google.search"
    assert rig.clock.sleeps == [2.0, 4.0]
    assert len(result.places) == 20
    assert rig.limiter.count("google.search") == 3  # page 1 plus two retries


async def test_retry_jitter_within_quarter() -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(TransportError("connect"), page_reply(2))
    result = await _collector(rig, transport).collect(make_query())
    assert result.block is None
    assert 1.5 <= rig.clock.sleeps[0] <= 2.5


async def test_connection_error_and_5xx_blocks() -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(*(TransportError("connect") for _ in range(3)))
    result = await _collector(rig, transport).collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.CONNECTION
    transport = ScriptedTransport().add(*(http_reply(503) for _ in range(3)))
    result = await _collector(make_rig(), transport).collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.HTTP_5XX


async def test_5xx_then_success_continues() -> None:
    transport = ScriptedTransport().add(http_reply(502), page_reply(4))
    result = await _collector(make_rig(), transport).collect(make_query())
    assert result.block is None
    assert len(result.places) == 4


async def test_undecodable_answer_never_escapes_the_collector() -> None:
    """A ``RequestError`` that is no ``TransportError`` is retried, then a ``CONNECTION`` block."""
    seen: list[httpx.Request] = []

    def garbled(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"nope")

    transport = HttpxTransport(
        fixed_user_agent(CHROME_UA),
        max_body_chars=8_000_000,
        transport=httpx.MockTransport(garbled),
    )
    try:
        result = await FastCollector(make_rig().deps, transport).collect(make_query())
    finally:
        await transport.aclose()
    assert result.block is not None and result.block.kind is BlockKind.CONNECTION
    assert len(seen) == 3  # the request, then the two retries


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        (http_reply(429), BlockKind.HTTP_429),
        (http_reply(403), BlockKind.HTTP_403),
        (http_reply(200, CAPTCHA_HTML), BlockKind.CAPTCHA),
        (http_reply(200, UNUSUAL_TRAFFIC_HTML), BlockKind.UNUSUAL_TRAFFIC),
        (http_reply(302, location="https://www.google.com/sorry/index"), BlockKind.UNUSUAL_TRAFFIC),
        (http_reply(302, location="https://consent.google.com/ml"), BlockKind.CONSENT_WALL),
        (http_reply(200, consent_html(["Reject all"])), BlockKind.CONSENT_WALL),
        (http_reply(200, "<html>hello</html>"), BlockKind.BOT_WALL),
        (http_reply(404, "nope"), BlockKind.BOT_WALL),
    ],
)
async def test_block_returned_not_raised(reply: object, kind: BlockKind) -> None:
    rig = make_rig()
    transport = ScriptedTransport().add(page_reply(20), reply)  # type: ignore[arg-type]
    result = await _collector(rig, transport).collect(make_query())
    assert result.block is not None
    assert result.block.kind is kind
    assert len(result.places) == 20
    assert not result.saturated
    assert len(transport.calls) == 2  # no retry for a refusal


async def test_empty_clean_vs_anomaly() -> None:
    transport = ScriptedTransport().add(page_reply(0))
    result = await _collector(make_rig(), transport).collect(make_query())
    assert result.block is None
    assert result.places == ()
    assert "empty_cell" in result.warnings
    mid = ")]}'\n" + json.dumps([None, "x" * 30_000])
    transport = ScriptedTransport().add(http_reply(200, mid))
    result = await _collector(make_rig(), transport).collect(make_query())
    assert result.block is not None
    assert result.block.kind is BlockKind.EMPTY_ANOMALY
    assert result.block.detail == "unrecognised_empty_shape"


async def test_fast_empty_cells_stay_blocked_after_a_failed_control() -> None:
    """Decision (d): once a control search failed, an empty page 0 is a block until one passes."""
    rig = make_rig(MapsTuning(empty_streak_limit=2))
    transport = ScriptedTransport().add(
        page_reply(7),  # a short page 0: the search stops there and becomes the control query
        page_reply(0),
        page_reply(0),
        page_reply(2),  # empty, then a thin control search
        page_reply(0),
        page_reply(2),  # latched: empty, re-checked right away, thin again
        page_reply(0),
        page_reply(15),  # empty, then a control search that passes
    )
    collector = FastCollector(rig.deps, transport)
    assert (await collector.collect(make_query())).block is None  # the control query to re-issue
    assert (await collector.collect(make_query())).block is None
    second = await collector.collect(make_query())
    assert second.block is not None and second.block.detail == "control_failed"
    third = await collector.collect(make_query())
    assert third.block is not None and third.block.detail == "control_failed"
    fourth = await collector.collect(make_query())
    assert fourth.block is None and "empty_control_passed" in fourth.warnings


async def test_large_payload_without_records_raises() -> None:
    big = ")]}'\n" + json.dumps([None, "x" * 150_000])
    transport = ScriptedTransport().add(http_reply(200, big))
    with pytest.raises(FormatChanged):
        await _collector(make_rig(), transport).collect(make_query())


async def test_fast_disabled() -> None:
    rig = make_rig(MapsTuning(fast_enabled=False))
    transport = ScriptedTransport()
    collector = _collector(rig, transport)
    assert collector.disabled_reason == "disabled"
    result = await collector.collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.BOT_WALL
    assert result.warnings == ("fast:disabled",)
    assert transport.calls == []


async def test_proxy_acquired_per_cell_and_reported() -> None:
    proxy = Proxy(url=SecretStr("http://u:p@proxy.example:8080"), scheme="http", label="p1")
    rig = make_rig(proxies=[proxy])
    transport = ScriptedTransport().add(page_reply(3))
    await _collector(rig, transport).collect(make_query())
    assert rig.proxies.acquired == [("c-1", proxy)]
    assert transport.calls[0][2] == proxy
    assert rig.proxies.reports == [(proxy, True)]
    transport = ScriptedTransport().add(http_reply(429))
    await _collector(rig, transport).collect(make_query())
    assert rig.proxies.reports[-1] == (proxy, False)


async def test_saturation_threshold_on_natural_end() -> None:
    result = await _collector(make_rig(), ScriptedTransport(default=paged(145))).collect(
        make_query()
    )
    assert len(result.places) == 145
    assert result.saturated
    result = await _collector(make_rig(), ScriptedTransport(default=paged(99))).collect(
        make_query()
    )
    assert not result.saturated


async def test_saturation_suppressed_outside_cell() -> None:
    transport = ScriptedTransport(default=paged(120, center=FAR))
    result = await _collector(make_rig(), transport).collect(make_query())
    assert not result.saturated
    assert "saturation_suppressed:outside_cell" in result.warnings


async def test_limited_view_warning_on_fast_batch() -> None:
    template = "search_state_austin_headless_limited.txt"
    body = search_body(synth_records(12, template=template))
    transport = ScriptedTransport().add(http_reply(200, body))
    result = await _collector(make_rig(), transport).collect(make_query())
    assert "limited_view" in result.warnings
    assert all(p.review_count is None for p in result.places)


async def test_warnings_contain_no_scraped_text() -> None:
    transport = ScriptedTransport().add(page_reply(20), http_reply(429, UNUSUAL_TRAFFIC_HTML))
    result = await _collector(make_rig(), transport).collect(make_query(language="fr"))
    names = {p.name for p in result.places}
    detail = result.block.detail if result.block is not None else None
    texts = [*result.warnings, detail or ""]
    assert not any(name in text for name in names for text in texts)
    assert all("unusual traffic" not in text.lower() for text in texts)
