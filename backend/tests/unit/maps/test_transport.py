"""Fast transports: httpx (headers, cookies, redirects, caps), in-page fetch, auto switch."""

import asyncio
from collections.abc import Callable

import httpx
import pytest

from leadatlas.domain import BlockKind, ConfigError
from leadatlas.maps.browser_playwright import EVALUATE_TIMEOUT_S
from leadatlas.maps.capture import ResponseCapture
from leadatlas.maps.fast import FastCollector
from leadatlas.maps.transport import HttpxTransport, TransportError, fixed_user_agent
from leadatlas.maps.transport_page import AutoTransport, InPageTransport, build_fast_transport
from leadatlas.maps.tuning import MapsTuning
from tests.fakes import FakeClock
from tests.unit.maps.collector_support import (
    CHROME_UA,
    FakeRequest,
    FakeResponse,
    PageScript,
    ScriptedTransport,
    http_reply,
    make_manager,
    make_query,
    make_rig,
    page_reply,
)

URL = "https://www.google.com/search"


def _transport(handler: object, *, max_chars: int = 1000) -> HttpxTransport:
    return HttpxTransport(
        fixed_user_agent(CHROME_UA),
        max_body_chars=max_chars,
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )


async def test_headers_and_no_cookies() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=")]}'\n[]", headers={"set-cookie": "NID=1; Path=/"})

    transport = _transport(handler)
    answer = await transport.get(URL, {"tbm": "map", "q": "x"}, timeout_s=5)
    await transport.get(URL, {"tbm": "map"}, timeout_s=5)
    assert answer.status == 200
    assert answer.body == ")]}'\n[]"
    first, second = seen
    assert first.headers["user-agent"] == CHROME_UA
    assert first.headers["accept-language"].startswith("en")
    assert "cookie" not in second.headers
    assert first.url.params["q"] == "x"
    assert not any(name.startswith("x-maps") for name in first.headers)
    await transport.aclose()


async def test_redirects_followed_same_site_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return httpx.Response(302, headers={"location": "/hop1"})
        if request.url.path == "/hop1":
            return httpx.Response(302, headers={"location": "https://www.google.com/hop2"})
        if request.url.path == "/hop2":
            return httpx.Response(302, headers={"location": "/hop3"})
        return httpx.Response(200, text="end")

    answer = await _transport(handler).get(URL, {}, timeout_s=5)
    assert answer.status == 302  # two hops at most
    assert answer.location == "https://www.google.com/hop3"


@pytest.mark.parametrize(
    "location", ["https://www.google.com/sorry/index?x=1", "https://consent.google.com/ml"]
)
async def test_block_redirects_are_not_followed(location: str) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": location})

    answer = await _transport(handler).get(URL, {}, timeout_s=5)
    assert answer.location == location
    assert len(calls) == 1


async def test_body_is_capped() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="x" * 5000)

    answer = await _transport(handler, max_chars=100).get(URL, {}, timeout_s=5)
    assert len(answer.body) == 101  # one more than the cap trips the parser's size guard


async def test_transport_errors() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(TransportError) as err:
        await _transport(timeout).get(URL, {}, timeout_s=5)
    assert err.value.kind == "timeout"
    with pytest.raises(TransportError) as err:
        await _transport(refused).get(URL, {}, timeout_s=5)
    assert err.value.kind == "connect"


def _garbled() -> httpx.Response:
    # A gzip header on a body that is not gzip: reading it raises ``httpx.DecodingError``, a
    # ``RequestError`` but not a ``TransportError``.
    return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"not gzip at all")


async def test_request_error_that_is_no_transport_error_is_a_connect_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _garbled()

    with pytest.raises(TransportError) as err:
        await _transport(handler).get(URL, {}, timeout_s=5)
    assert err.value.kind == "connect"
    assert isinstance(err.value.__cause__, httpx.DecodingError)


async def test_whole_request_timeout() -> None:
    async def slow(_request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        return httpx.Response(200)  # pragma: no cover

    with pytest.raises(TransportError) as err:
        await _transport(slow).get(URL, {}, timeout_s=0.01)
    assert err.value.kind == "timeout"


async def test_headless_or_empty_user_agent_rejected() -> None:
    for value in ("Mozilla/5.0 HeadlessChrome/158.0", "  "):
        transport = HttpxTransport(fixed_user_agent(value), max_body_chars=10)
        with pytest.raises(ConfigError):
            await transport.user_agent()


async def test_user_agent_read_once() -> None:
    reads: list[int] = []

    async def source() -> str:
        reads.append(1)
        return CHROME_UA

    transport = HttpxTransport(source, max_body_chars=10)
    assert await transport.user_agent() == CHROME_UA
    assert await transport.user_agent() == CHROME_UA
    assert reads == [1]


# ---------------------------------------------------------------- in-page and auto

NO_CONSENT: dict[str, object] = {"consent_form": False, "controls": []}


async def test_in_page_transport_fetches_same_origin() -> None:
    rig = make_rig()
    ok = _ok()
    script = PageScript(probes=[NO_CONSENT], fetches=[ok, ok])
    manager, _ = make_manager(rig, [script])
    transport = InPageTransport(manager, rig.clock, rig.deps.tuning)
    first = await transport.get(URL, {"q": "a b"}, timeout_s=2)
    await transport.get(URL, {}, timeout_s=2)
    assert (first.status, first.body, first.content_type) == (200, "b", "application/json")
    assert script.fetch_args[0] == [f"{URL}?q=a+b", 2000, 8_000_001]
    await transport.aclose()


@pytest.mark.parametrize(
    ("raw", "kind"), [({"ok": False, "timeout": True}, "timeout"), ({"ok": False}, "connect")]
)
async def test_in_page_transport_errors(raw: object, kind: str) -> None:
    rig = make_rig()
    script = PageScript(probes=[NO_CONSENT], fetches=[raw])
    manager, _ = make_manager(rig, [script])
    with pytest.raises(TransportError) as err:
        await InPageTransport(manager, rig.clock, rig.deps.tuning).get(URL, {}, timeout_s=1)
    assert err.value.kind == kind


async def test_in_page_consent_wall_is_a_consent_block_without_retries() -> None:
    """A consent wall on the in-page home page is a ``CONSENT_WALL`` block, not a connection
    problem: no retry, and the walled context is retired rather than pooled."""
    rig = make_rig()
    wall = {"consent_form": True, "controls": []}
    script = PageScript(probes=[wall])
    manager, launcher = make_manager(rig, [script])
    transport = InPageTransport(manager, rig.clock, rig.deps.tuning)
    result = await FastCollector(rig.deps, transport).collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.CONSENT_WALL
    assert result.block.target == "google.search"
    assert rig.clock.sleeps == []  # no retry: nothing was wrong with the connection
    assert script.fetch_args == []  # no request went through a page that never left consent
    assert launcher.browsers[0].contexts[1].closed
    await transport.aclose()


def _ok(body: str = "b") -> dict[str, object]:
    return {"ok": True, "status": 200, "url": URL, "content_type": "application/json", "body": body}


async def test_in_page_fetch_times_out_before_the_evaluate_cap() -> None:
    """A slow answer is reported by the page itself: a TIMEOUT, never an evaluate that gave up."""
    rig = make_rig()
    slow: dict[str, object] = {"ok": False, "timeout": True}
    script = PageScript(probes=[NO_CONSENT], fetches=[slow, slow, slow])
    manager, _ = make_manager(rig, [script])
    transport = InPageTransport(manager, rig.clock, rig.deps.tuning)
    result = await FastCollector(rig.deps, transport).collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.TIMEOUT
    first = script.fetch_args[0]
    assert isinstance(first, list) and first[1] == 9000  # the 10 s evaluate cap, 1 s of margin
    await transport.aclose()


async def test_abandoned_in_page_fetch_is_aborted_before_the_next_one() -> None:
    rig = make_rig()
    script = PageScript(probes=[NO_CONSENT], fetches=[None, _ok()])
    manager, _ = make_manager(rig, [script])
    transport = InPageTransport(manager, rig.clock, rig.deps.tuning)
    with pytest.raises(TransportError) as err:
        await transport.get(URL, {}, timeout_s=1)  # no answer at all; the fetch may still run
    assert err.value.kind == "connect"
    assert script.aborts == 0
    assert (await transport.get(URL, {}, timeout_s=1)).body == "b"
    assert script.aborts == 1  # the abandoned fetch was stopped before this one started
    await transport.aclose()


async def test_in_page_evaluate_cap_is_a_timeout_not_a_connection_error() -> None:
    """The Python-side cap fired: ``evaluate`` answers ``None`` after the request's time."""
    rig = make_rig()
    script = PageScript(probes=[NO_CONSENT], fetches=[None])
    manager, _ = make_manager(rig, [script])
    transport = InPageTransport(manager, rig.clock, rig.deps.tuning)
    script.on_evaluate = lambda: rig.clock.advance(EVALUATE_TIMEOUT_S)
    with pytest.raises(TransportError) as err:
        await transport.get(URL, {}, timeout_s=15)
    assert err.value.kind == "timeout"
    await transport.aclose()


@pytest.mark.parametrize(
    ("failing", "kind"), [("nav_failures", "connect"), ("nav_timeouts", "timeout")]
)
async def test_in_page_home_navigation_failure_kind(failing: str, kind: str) -> None:
    rig = make_rig()
    script = PageScript(probes=[NO_CONSENT])
    setattr(script, failing, 1)
    manager, _ = make_manager(rig, [script])
    with pytest.raises(TransportError) as err:
        await InPageTransport(manager, rig.clock, rig.deps.tuning).get(URL, {}, timeout_s=1)
    assert err.value.kind == kind


async def test_concurrent_first_requests_build_one_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[httpx.AsyncClient] = []

    class Counted(httpx.AsyncClient):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(**kwargs)  # type: ignore[arg-type]  # forwarded unchanged
            built.append(self)

    async def slow_ua() -> str:
        await asyncio.sleep(0)
        return CHROME_UA

    monkeypatch.setattr(httpx, "AsyncClient", Counted)
    mock = httpx.MockTransport(lambda _request: httpx.Response(200, text="ok"))
    transport = HttpxTransport(slow_ua, max_body_chars=10, transport=mock)
    await asyncio.gather(*(transport.get(URL, {}, timeout_s=5) for _ in range(2)))
    assert len(built) == 1
    await transport.aclose()


async def test_auto_transport_switches_after_refusal() -> None:
    primary = ScriptedTransport().add(http_reply(403))
    fallback = ScriptedTransport().add(page_reply(1), page_reply(2))
    auto = AutoTransport(primary, fallback)
    assert (await auto.get(URL, {}, timeout_s=1)).status == 403
    assert auto.switched
    await auto.get(URL, {}, timeout_s=1)
    assert (len(primary.calls), len(fallback.calls)) == (1, 1)
    clean = AutoTransport(ScriptedTransport().add(http_reply(429)), ScriptedTransport())
    await clean.get(URL, {}, timeout_s=1)
    assert not clean.switched  # 429 refuses the address, not the transport
    await clean.aclose()


def test_build_fast_transport_by_setting() -> None:
    rig = make_rig()
    manager, _ = make_manager(rig, [PageScript()])
    clock = FakeClock()
    plain = build_fast_transport(MapsTuning(fast_transport="httpx"), manager, clock)
    assert isinstance(plain, HttpxTransport)
    in_page = build_fast_transport(MapsTuning(fast_transport="in_page"), manager, clock)
    assert isinstance(in_page, InPageTransport)
    auto = build_fast_transport(MapsTuning(fast_user_agent=CHROME_UA), manager, clock)
    assert isinstance(auto, AutoTransport)


async def test_build_fast_transport_reads_chrome_ua() -> None:
    rig = make_rig()
    manager, launcher = make_manager(rig, [PageScript()])
    transport = build_fast_transport(MapsTuning(fast_transport="httpx"), manager, rig.clock)
    assert isinstance(transport, HttpxTransport)
    assert await transport.user_agent() == CHROME_UA
    assert len(launcher.browsers) == 1


# ---------------------------------------------------------------- capture


async def test_capture_records_matching_responses_only() -> None:
    capture = ResponseCapture(max_chars=3)
    capture.on_response(FakeResponse("https://www.google.com/search?tbm=map&q=x", 200, "abcdef"))
    capture.on_response(FakeResponse("https://www.google.com/maps/vt?x", 200, "tile"))
    capture.on_response(FakeResponse("https://www.google.com/search?tbm=map&q=y", 200, None))
    items = await capture.drain()
    assert [(i.status, i.body) for i in items] == [(200, "abcd"), (200, None)]
    assert await capture.drain() == []
    await capture.wait_inflight(FakeClock(), 1.0)
    assert capture.inflight == 0
    await capture.aclose()


async def test_capture_aclose_cancels_reads() -> None:
    class Slow:
        url = "https://www.google.com/search?tbm=map"
        status = 200

        async def text(self) -> str:
            await asyncio.Event().wait()
            return ""  # pragma: no cover

    capture = ResponseCapture(max_chars=10)
    capture.on_response(Slow())
    clock = FakeClock()
    await capture.wait_inflight(clock, 0.3)
    assert capture.inflight == 1
    assert sum(clock.sleeps) == pytest.approx(0.3)
    await capture.aclose()
    assert capture.inflight == 0


async def _answer_when_polled(clock: FakeClock, polls: int, answer: Callable[[], None]) -> None:
    """Call ``answer`` once the capture's wait has slept ``polls`` times; give up after a while."""
    for _ in range(10_000):
        if clock.sleeps.count(0.1) >= polls:
            answer()
            return
        await asyncio.sleep(0)


async def test_wait_inflight_waits_for_a_matching_request_still_in_flight() -> None:
    """A search request whose answer has not arrived yet is waited for (02 §4.4 N step 4)."""
    clock = FakeClock()
    capture = ResponseCapture(max_chars=10)
    capture.on_request(FakeRequest("https://www.google.com/search?tbm=map&q=x"))
    capture.on_request(FakeRequest("https://www.google.com/maps/vt?lyrs=m&x=1"))  # a tile
    assert capture.inflight == 1
    answer = FakeResponse("https://www.google.com/search?tbm=map&q=x", 200, "late")
    awaiter = asyncio.create_task(
        _answer_when_polled(clock, 2, lambda: capture.on_response(answer))
    )
    await capture.wait_inflight(clock, 1.0)
    await awaiter
    assert 0 < sum(clock.sleeps) < 1.0  # waited for the answer and its body, not to the timeout
    assert capture.inflight == 0
    assert [(i.status, i.body) for i in await capture.drain()] == [(200, "late")]


async def test_inflight_counts_requests_on_the_configured_origin() -> None:
    origin = "http://127.0.0.1:8765"
    capture = ResponseCapture(max_chars=10, origin=origin)
    capture.on_request(FakeRequest(f"{origin}/search?tbm=map&q=x"))
    assert capture.inflight == 1
    capture.on_request(FakeRequest("https://www.google.com/search?tbm=map&q=x"))
    assert capture.inflight == 1  # another origin is exclusive


async def test_failed_request_is_no_longer_in_flight() -> None:
    url = "https://www.google.com/search?tbm=map&q=aborted"
    clock = FakeClock()
    capture = ResponseCapture(max_chars=10)
    capture.on_request(FakeRequest(url))
    capture.on_request_failed(FakeRequest(url))
    await capture.wait_inflight(clock, 1.0)
    assert clock.sleeps == []
    assert capture.inflight == 0


async def test_wait_inflight_is_bounded() -> None:
    clock = FakeClock()
    capture = ResponseCapture(max_chars=10)
    capture.on_request(FakeRequest("https://www.google.com/search?tbm=map&q=never"))
    await capture.wait_inflight(clock, 0.3)
    assert clock.sleeps == [0.1, 0.1, 0.1]
    assert capture.inflight == 1
