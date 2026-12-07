"""HybridCollector: fast first, browser only for transport-level refusals (02-maps.md §5)."""

import asyncio

import pytest

from leadatlas.domain import (
    BlockKind,
    CellId,
    CellQuery,
    CollectMode,
    CollectResult,
    FormatChanged,
    PlaceCollector,
)
from leadatlas.maps.fast import FastCollector
from leadatlas.maps.hybrid import HybridCollector
from leadatlas.maps.tuning import MapsTuning
from tests.fakes import ScriptedCollector
from tests.fakes.google_server import CAPTCHA_HTML, UNUSUAL_TRAFFIC_HTML
from tests.unit.maps.collector_support import (
    ParkedTransport,
    Rig,
    ScriptedTransport,
    http_reply,
    make_query,
    make_rig,
    page_reply,
)


class RaisingCollector:
    mode = CollectMode.DETAILED

    def __init__(self) -> None:
        self.calls = 0

    async def collect(self, _query: CellQuery) -> CollectResult:
        self.calls += 1
        raise FormatChanged("browser too")


def _browser_result(rig: Rig, count: int = 3, start: int = 0) -> CollectResult:
    places = rig.deps.parser.parse_search(page_reply(count, start=start).body).places
    return CollectResult(places=places, saturated=False, pages_fetched=1, block=None)


def _hybrid(
    rig: Rig, transport: ScriptedTransport, browser: PlaceCollector
) -> tuple[HybridCollector, FastCollector]:
    fast = FastCollector(rig.deps, transport)
    hybrid = HybridCollector(
        fast,
        browser,
        rate_limiter=rig.limiter,
        clock=rig.clock,
        tuning=rig.deps.tuning,
    )
    return hybrid, fast


async def test_hybrid_returns_fast_when_clean() -> None:
    rig = make_rig()
    browser = ScriptedCollector(mode=CollectMode.DETAILED)
    hybrid, _ = _hybrid(rig, ScriptedTransport().add(page_reply(5)), browser)
    result = await hybrid.collect(make_query())
    assert len(result.places) == 5
    assert browser.queries == []
    assert hybrid.mode is CollectMode.HYBRID


@pytest.mark.parametrize(
    "reply", [http_reply(200, CAPTCHA_HTML), http_reply(200, UNUSUAL_TRAFFIC_HTML), http_reply(429)]
)
async def test_hybrid_no_fallback_on_ip_level_block(reply: object) -> None:
    rig = make_rig()
    browser = ScriptedCollector(mode=CollectMode.DETAILED)
    hybrid, _ = _hybrid(rig, ScriptedTransport().add(reply), browser)  # type: ignore[arg-type]
    result = await hybrid.collect(make_query())
    assert result.block is not None
    assert browser.queries == []
    assert rig.limiter.count("google.search") == 0


async def test_hybrid_falls_back_and_merges() -> None:
    rig = make_rig()
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig, 3, start=18)})
    transport = ScriptedTransport().add(page_reply(20), http_reply(403))
    hybrid, _ = _hybrid(rig, transport, browser)
    result = await hybrid.collect(make_query())
    assert len(browser.queries) == 1
    assert len(result.places) == 21  # 20 from fast, 3 from browser of which 2 overlap
    assert "fast:fallback:http_403" in result.warnings
    assert result.block is None
    assert result.pages_fetched == 2
    assert rig.limiter.count("google.search") == 2  # fast page 1, then the browser search


async def test_hybrid_fast_switch() -> None:
    rig = make_rig(MapsTuning(fast_off_after_failures=3, fast_off_s=600))
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig)})
    transport = ScriptedTransport().add(*(http_reply(403) for _ in range(3)))
    hybrid, _ = _hybrid(rig, transport, browser)
    for _ in range(3):
        await hybrid.collect(make_query())
    skipped = await hybrid.collect(make_query())
    assert skipped.warnings[0] == "fast:skipped:switch_open"
    assert len(transport.calls) == 3
    rig.clock.advance(601)
    transport.add(http_reply(403))
    probe = await hybrid.collect(make_query())  # one probe, which fails and re-opens
    assert "fast:fallback:http_403" in probe.warnings
    again = await hybrid.collect(make_query())
    assert again.warnings[0] == "fast:skipped:switch_open"
    rig.clock.advance(601)
    transport.add(page_reply(4))
    assert len((await hybrid.collect(make_query())).places) == 4  # probe succeeds: closed
    transport.add(page_reply(2))
    assert len((await hybrid.collect(make_query())).places) == 2


async def test_hybrid_address_block_during_probe_frees_probe() -> None:
    rig = make_rig(MapsTuning(fast_off_after_failures=1))
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig)})
    transport = ScriptedTransport().add(http_reply(403))
    hybrid, _ = _hybrid(rig, transport, browser)
    await hybrid.collect(make_query())
    rig.clock.advance(601)
    transport.add(http_reply(429), page_reply(1))
    assert (await hybrid.collect(make_query())).block is not None
    assert len((await hybrid.collect(make_query())).places) == 1


async def test_hybrid_probe_cancelled_frees_the_probe_slot() -> None:
    """A probe search that is cancelled leaves no verdict: the next search may probe again."""
    rig = make_rig(MapsTuning(fast_off_after_failures=1))
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig)})
    transport = ParkedTransport().add(http_reply(403))
    transport.release.set()
    hybrid, _ = _hybrid(rig, transport, browser)
    await hybrid.collect(make_query())  # one failure opens the switch
    rig.clock.advance(601)
    transport.release.clear()
    transport.add(http_reply(403))
    probe = asyncio.create_task(hybrid.collect(make_query()))
    for _ in range(10):  # the probe is now parked inside its fast request
        await asyncio.sleep(0)
    assert transport.arrived == 2  # the parked call is the probe: its request was sent
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe
    transport.release.set()
    transport.add(http_reply(403))
    again = await hybrid.collect(make_query())
    assert "fast:fallback:http_403" in again.warnings  # fast was probed again, not skipped


async def test_hybrid_probe_error_frees_the_probe_slot() -> None:
    """Any exception but ``FormatChanged`` leaves no verdict on the probe either."""
    rig = make_rig(MapsTuning(fast_off_after_failures=1))
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig)})
    transport = ScriptedTransport().add(http_reply(403))
    hybrid, _ = _hybrid(rig, transport, browser)
    await hybrid.collect(make_query())
    rig.clock.advance(601)
    transport.add(RuntimeError("bug in fast"))
    with pytest.raises(RuntimeError, match="bug in fast"):
        await hybrid.collect(make_query())
    transport.add(http_reply(403))
    again = await hybrid.collect(make_query())
    assert "fast:fallback:http_403" in again.warnings


async def test_hybrid_format_changed_in_fast() -> None:
    rig = make_rig()
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig)})
    big = ")]}'\n[" + '"x",' * 40_000 + "null]"
    hybrid, _ = _hybrid(rig, ScriptedTransport().add(http_reply(200, big)), browser)
    result = await hybrid.collect(make_query())
    assert result.warnings[0] == "fast:format_changed"
    assert len(result.places) == 3
    skipped = await hybrid.collect(make_query())  # the switch is open for an hour
    assert skipped.warnings[0] == "fast:skipped:switch_open"
    raising = RaisingCollector()
    hybrid, _ = _hybrid(make_rig(), ScriptedTransport().add(http_reply(200, big)), raising)
    with pytest.raises(FormatChanged):
        await hybrid.collect(make_query())


async def test_hybrid_disabled_fast_goes_to_browser() -> None:
    rig = make_rig(MapsTuning(fast_enabled=False))
    browser = ScriptedCollector({CellId("c-1"): _browser_result(rig)})
    transport = ScriptedTransport()
    hybrid, _ = _hybrid(rig, transport, browser)
    result = await hybrid.collect(make_query())
    assert result.warnings[0] == "fast:skipped:disabled"
    assert transport.calls == []


async def test_hybrid_browser_block_is_returned() -> None:
    rig = make_rig()
    signal_result = CollectResult(
        places=(),
        saturated=False,
        pages_fetched=0,
        block=(await _blocked(rig)).block,
    )
    browser = ScriptedCollector({CellId("c-1"): signal_result})
    hybrid, _ = _hybrid(rig, ScriptedTransport().add(http_reply(200, "<html>")), browser)
    result = await hybrid.collect(make_query())
    assert result.block is not None and result.block.kind is BlockKind.HTTP_429
    assert "fast:fallback:bot_wall" in result.warnings


async def _blocked(rig: Rig) -> CollectResult:
    return await FastCollector(rig.deps, ScriptedTransport().add(http_reply(429))).collect(
        make_query()
    )
