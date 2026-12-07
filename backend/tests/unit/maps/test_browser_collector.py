"""BrowserCollector over a scripted Maps page (02-maps.md section 4); no Chrome needed."""

import asyncio
from collections.abc import Sequence

import pytest
from pydantic import SecretStr

from leadatlas.domain import BlockKind, CollectResult, FormatChanged, PlaceSource, Proxy
from leadatlas.maps.browser_collector import BrowserCollector
from leadatlas.maps.capture import INFLIGHT_POLL_S
from leadatlas.maps.tuning import CONSENT_POLL_S, FEED_POLL_S, MapsTuning
from leadatlas.maps.urls import maps_search_url
from tests.fakes.google_server import (
    SORRY_PATH,
    UNUSUAL_TRAFFIC_HTML,
    empty_body,
    search_body,
    synth_records,
)
from tests.unit.maps.collector_support import (
    FakeLauncher,
    FakeResponse,
    PageScript,
    Rig,
    ScriptedPage,
    feed,
    make_manager,
    make_query,
    make_rig,
    state_of,
)

XHR = "https://www.google.com/search?tbm=map&authuser=0&hl=en&q=coffee"
FAKE = "http://127.0.0.1:8765"
"""Another Google origin, as the offline end-to-end tests configure one."""
NOT_PRESENT: dict[str, object] = {"consent_form": False, "controls": []}
PLACE_URL = "https://www.google.com/maps/place/Fixture+Place+0/data=!4m2!3m1!1s0x1:0x2"
SORRY = "https://www.google.com" + SORRY_PATH


def _search(**fields: object) -> PageScript:
    values: dict[str, object] = {
        "probes": [NOT_PRESENT],
        "states": [state_of(20)],
        "metrics": [feed(1000, 20)],
    }
    values.update(fields)
    return PageScript(**values)  # type: ignore[arg-type]


def _batch(start: int, count: int = 20, *, status: int = 200) -> list[object]:
    return [
        FakeResponse(f"{XHR}&ech={start}", status, search_body(synth_records(count, start=start)))
    ]


async def _run(
    scripts: list[PageScript], tuning: MapsTuning | None = None, **query: object
) -> tuple[CollectResult, Rig, FakeLauncher]:
    rig = make_rig(tuning)
    manager, launcher = make_manager(rig, scripts)
    result = await BrowserCollector(rig.deps, manager).collect(make_query(**query))
    return result, rig, launcher


def _search_page(launcher: FakeLauncher, index: int = 0) -> ScriptedPage:
    context = launcher.browsers[-1].contexts[1 + index]
    page = context.pages[0]
    assert isinstance(page, ScriptedPage)
    return page


async def test_branch_n_merges_captured_batches() -> None:
    script = _search(
        metrics=[feed(1000, 20), feed(2000, 40), feed(3000, 60), feed(3100, 65, end=True)],
        responses_on_scroll=[_batch(20), _batch(40), _batch(60, 5)],
    )
    result, _, launcher = await _run([script])
    assert len(result.places) == 65
    assert result.pages_fetched == 4  # state blob plus three captured responses
    assert result.block is None
    assert not result.saturated
    sources = {p.source for p in result.places}
    assert sources == {PlaceSource.SEARCH_STATE, PlaceSource.SEARCH_XHR}
    page = _search_page(launcher)
    assert page.gotos == [maps_search_url(make_query(), language="en")]
    assert page.closed


async def test_natural_end_saturated_at_threshold() -> None:
    script = _search(
        metrics=[feed(1000, 20), *(feed(1000 * (i + 2), 20 * (i + 2)) for i in range(5)),
                 feed(9000, 120, end=True)],
        responses_on_scroll=[_batch(20 * (i + 1)) for i in range(5)],
    )  # fmt: skip
    result, _, _ = await _run([script])
    assert len(result.places) == 120
    assert result.saturated


async def test_a_matching_request_in_flight_at_the_end_is_waited_for() -> None:
    """02 §4.4 N step 4: the last scroll's request is answered after the feed already ended."""
    late = f"{XHR}&ech=40"
    script = _search(
        metrics=[feed(1000, 20), feed(2000, 40), feed(3000, 60, end=True)],
        responses_on_scroll=[_batch(20)],
        requests_on_scroll=[[], [late]],
    )
    rig = make_rig()
    manager, launcher = make_manager(rig, [script])
    body = search_body(synth_records(5, start=40))

    def answer() -> None:
        page = _search_page(launcher)
        assert isinstance(page, ScriptedPage)
        page.deliver(FakeResponse(late, 200, body))

    real_sleep = rig.clock.sleep

    async def sleep(seconds: float) -> None:
        await real_sleep(seconds)
        if rig.clock.sleeps.count(INFLIGHT_POLL_S) == 2:  # the wait is on its second poll
            answer()

    rig.clock.sleep = sleep  # type: ignore[method-assign]  # the network answers mid-wait
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert len(result.places) == 45  # 20 from the state, 20 from a batch, 5 from the late answer
    assert result.pages_fetched == 3
    assert result.block is None


async def test_preload_response_is_not_counted_as_a_second_page() -> None:
    """The page's own first search response repeats the state blob: one page, not two."""
    script = _search(
        metrics=[
            feed(1000, 20),
            feed(2000, 40),
            feed(3000, 60),
            feed(4000, 80),
            feed(4100, 85, end=True),
        ],
        responses_on_scroll=[_batch(0), _batch(20), _batch(40), _batch(60, 5)],
    )
    result, _, _ = await _run([script])
    assert len(result.places) == 65  # 20 from the state and 20 + 20 + 5 from later batches
    assert result.pages_fetched == 4  # the state already holds the first 20 records


async def test_scroll_stops_on_unchanged_height() -> None:
    result, rig, _ = await _run([_search(metrics=[feed(1000, 20)])])
    assert result.block is None
    assert len(result.places) == 20
    assert rig.clock.sleeps.count(0.5) == 1  # back-off after the first unchanged reading


async def test_scroll_stops_on_time_cap() -> None:
    growing = [feed(100 * i, 10 * i) for i in range(1, 50)]
    result, _, _ = await _run([_search(metrics=growing)], MapsTuning(scroll_time_cap_s=0.0))
    assert "incomplete:scroll_cap" in result.warnings
    assert not result.saturated


async def test_scroll_stops_on_iteration_cap() -> None:
    growing = [feed(100 * i, 10 * i) for i in range(1, 50)]
    script = _search(metrics=growing)
    result, _, _ = await _run([script], MapsTuning(scroll_max_iterations=2))
    assert "incomplete:scroll_cap" in result.warnings
    assert len(script.metrics) == 49 - 2


async def test_collect_budget_stop_is_incomplete_and_never_saturated() -> None:
    """The budget ending is no cap on the list: never saturated, and never silent."""
    script = _search(states=[state_of(60)], metrics=[feed(100, 20)] * 10)
    result, _, _ = await _run([script], MapsTuning(collect_budget_s=1.0))
    assert len(result.places) == 60
    assert not result.saturated  # half the threshold would read as saturated under a scroll cap
    assert result.block is None
    assert result.warnings == ("incomplete:collect_budget",)


async def test_collect_budget_also_ends_the_feed_wait() -> None:
    """``maps_collect_budget_s`` bounds every stage of a search, not only the scroll."""
    rig = make_rig(MapsTuning(collect_budget_s=1.0))
    manager, _ = make_manager(rig, [_search(metrics=[], states=[None])])
    started = rig.clock.now()
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert result.block is None  # nothing refused us: the search simply ran out of time
    assert result.warnings == ("incomplete:collect_budget",)
    assert (rig.clock.now() - started).total_seconds() <= 1.0 + 2 * FEED_POLL_S


async def test_collect_budget_cuts_the_wait_for_consent_to_leave() -> None:
    """A consent wait the budget ends is incomplete, never a consent block (README)."""
    stuck = {"consent_form": True, "controls": [{"index": 0, "text": "Reject all"}]}
    rig = make_rig(MapsTuning(collect_budget_s=1.0))
    manager, _ = make_manager(rig, [_search(probes=[stuck])])  # the click never leaves consent
    started = rig.clock.now()
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert result.block is None
    assert "incomplete:collect_budget" in result.warnings
    assert (rig.clock.now() - started).total_seconds() <= 1.0 + CONSENT_POLL_S


async def test_budget_spent_before_the_state_loaded_is_incomplete_not_a_block() -> None:
    """Waiting for the state until the budget ends proves nothing: neither a block nor an
    empty cell."""
    tuning = MapsTuning(collect_budget_s=1.0, feed_wait_s=0.1, state_wait_s=10.0)
    rig = make_rig(tuning)
    manager, _ = make_manager(rig, [_search(metrics=[], states=[None])])
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert result.block is None
    assert result.warnings == ("incomplete:collect_budget",)


async def test_scroll_stops_at_max_results() -> None:
    script = _search(
        metrics=[feed(1000 * i, 20 * i) for i in range(1, 10)],
        responses_on_scroll=[_batch(20), _batch(40), _batch(60)],
    )
    result, _, _ = await _run([script], max_results=30)
    assert len(result.places) == 40
    assert not result.saturated


async def test_scroll_stops_on_no_new() -> None:
    # The first captured batch is the page's own preload (the state's records again, skipped);
    # three later batches that add nothing then end the list.
    script = _search(
        metrics=[feed(1000 * i, 20 * i) for i in range(1, 10)],
        responses_on_scroll=[_batch(0) for _ in range(4)],
    )
    result, _, _ = await _run([script])
    assert len(result.places) == 20
    assert result.block is None
    assert len(script.metrics) == 9 - 4
    assert result.pages_fetched == 4  # the state and three repeated pages; the preload is not one


async def test_feed_without_cards_is_anomaly() -> None:
    script = _search(states=[empty_body()], metrics=[feed(500, 0)])
    result, _, _ = await _run([script])
    assert result.block is not None
    assert result.block.kind is BlockKind.EMPTY_ANOMALY
    assert result.block.detail == "feed_without_cards"


async def test_failed_feed_read_mid_scroll_is_not_a_block() -> None:
    """A read answering ``None`` mid-scroll (script error, page between documents) is no block."""
    unreadable: dict[str, object] | None = None
    script = _search(
        metrics=[feed(100, 20), feed(200, 40), feed(300, 60), unreadable, feed(400, 80)]
    )
    result, _, _ = await _run([script])
    assert result.block is None
    assert len(result.places) == 20
    assert "feed_read_failed:1" in result.warnings


async def test_feed_that_showed_cards_is_never_without_cards() -> None:
    """The feed had cards when scrolling began: later card-less readings are no anomaly."""
    bare: dict[str, object] = feed(1000, 0)
    result, _, _ = await _run([_search(metrics=[feed(1000, 20), bare, bare, bare])])
    assert result.block is None
    assert len(result.places) == 20


async def test_anemic_state_reloads_once() -> None:
    script = _search(states=[empty_body(), empty_body(), state_of(20)])
    result, _, launcher = await _run([script])
    page = _search_page(launcher)
    built = maps_search_url(make_query(), language="en")
    assert page.gotos == [built, built]
    assert len(result.places) == 0  # the reloaded state was still anemic; no second reload


async def test_anemic_state_reloads_whatever_the_feed_looked_like_at_first_sight() -> None:
    """Cards can render after the feed appears: the reload looks at the feed when the state turns
    out anemic, not at the first sighting of the feed (02 §4.2 step 8)."""
    script = _search(states=[empty_body(), state_of(20)], metrics=[feed(1000, 20)], late_cards=True)
    result, _, launcher = await _run([script])
    built = maps_search_url(make_query(), language="en")
    assert _search_page(launcher).gotos == [built, built]  # reloaded once
    assert len(result.places) == 20


async def test_anemic_state_with_a_cardless_feed_is_not_reloaded() -> None:
    """No card ever: reloading cannot help, and the scroll then reports the broken feed."""
    script = _search(states=[empty_body()], metrics=[feed(500, 0)])
    result, _, launcher = await _run([script])
    assert _search_page(launcher).gotos == [maps_search_url(make_query(), language="en")]
    assert result.block is not None and result.block.detail == "feed_without_cards"


async def test_block_marker_while_scrolling() -> None:
    sorry = {**feed(2000, 40), "url": "https://www.google.com/sorry/index"}
    result, _, launcher = await _run([_search(metrics=[feed(1000, 20), sorry])])
    assert result.block is not None and result.block.kind is BlockKind.UNUSUAL_TRAFFIC
    assert len(result.places) == 20
    assert launcher.browsers[0].contexts[1].closed  # retired after the block


async def test_blocked_captured_response() -> None:
    blocked = [FakeResponse(XHR, 429, UNUSUAL_TRAFFIC_HTML)]
    script = _search(metrics=[feed(1000, 20), feed(2000, 40)], responses_on_scroll=[blocked])
    result, _, _ = await _run([script])
    assert result.block is not None and result.block.kind is BlockKind.UNUSUAL_TRAFFIC


async def test_branch_n_handler_never_raises() -> None:
    lost = [FakeResponse(XHR, 200, None), FakeResponse("https://www.google.com/gen_204", 204, "")]
    script = _search(metrics=[feed(1000, 20), feed(2000, 40)], responses_on_scroll=[lost])
    result, _, _ = await _run([script])
    assert result.block is None
    assert "xhr_body_unavailable" in result.warnings


async def test_block_on_landing_page() -> None:
    """A refusal at a ``/sorry/`` URL is caught on landing, whatever the document says."""
    sorry = _search(content="", url_after_goto=SORRY)
    result, _, _ = await _run([sorry])
    assert result.block is not None and result.block.kind is BlockKind.UNUSUAL_TRAFFIC
    assert result.places == ()


async def test_unlucky_business_name_in_the_feed_is_no_block() -> None:
    """Decision (c): the feed lists "Unusual Traffic Bar & Grill"; that is no refusal."""
    page = (
        "<html><head><title>coffee shop - Google Maps</title></head><body>"
        '<div role="feed"><a href="/maps/place/a">Unusual Traffic Bar &amp; Grill</a>'
        '<div class="g-recaptcha"></div></div></body></html>'
    )
    result, _, _ = await _run([_search(content=page)])
    assert result.block is None
    assert len(result.places) == 20


async def test_navigation_timeout_retried_once_then_blocks() -> None:
    result, _, _ = await _run([_search(nav_timeouts=1)])
    assert result.block is None
    result, _, _ = await _run([_search(nav_timeouts=2)])
    assert result.block is not None and result.block.kind is BlockKind.TIMEOUT


async def test_single_result_redirect() -> None:
    script = _search(url_after_goto=PLACE_URL, metrics=[], states=[state_of(1)])
    result, _, _ = await _run([script])
    assert len(result.places) == 1
    assert not result.saturated
    place = result.places[0]
    assert place.source is PlaceSource.PLACE_STATE
    assert place.maps_url == PLACE_URL


async def test_no_feed_clean_empty_and_not_loaded() -> None:
    result, _, _ = await _run([_search(metrics=[], states=[empty_body()])])
    assert result.block is None
    assert "empty_cell" in result.warnings
    result, _, _ = await _run([_search(metrics=[], states=[None])])
    assert result.block is not None and result.block.detail == "page_not_loaded"


async def test_consent_then_search() -> None:
    probe = {"consent_form": True, "controls": [
        {"index": 0, "text": "Accept all", "form_action": "https://consent.google.com/save"},
        {"index": 1, "text": "Reject all", "form_action": "https://consent.google.com/save"},
    ]}  # fmt: skip

    def leave(page: ScriptedPage) -> None:
        page.set_url("https://www.google.com/maps?hl=en")
        page.script.probes = [NOT_PRESENT]

    script = _search(probes=[probe], on_click=leave)
    result, _, launcher = await _run([script])
    page = _search_page(launcher)
    assert page.clicks == [1]
    assert len(page.gotos) == 2  # back to the built search URL after dismissal
    assert len(result.places) == 20


async def test_consent_wall_and_repeat() -> None:
    wall = {"consent_form": True, "controls": [{"index": 0, "text": "Accept all"}]}
    result, _, _ = await _run([_search(probes=[wall])])
    assert result.block is not None and result.block.kind is BlockKind.CONSENT_WALL
    reject = {"consent_form": True, "controls": [{"index": 0, "text": "Reject all"}]}

    def leave(page: ScriptedPage) -> None:
        page.set_url("https://www.google.com/maps?hl=en")
        page.script.probes = [NOT_PRESENT]

    script = _search(probes=[reject], on_click=leave,
                     url_after_goto="https://consent.google.com/ml")  # fmt: skip
    result, _, _ = await _run([script])
    assert result.block is not None and result.block.detail == "consent_repeated"


async def test_consent_in_an_unknown_language_is_a_consent_wall_block() -> None:
    """Decision (b): nothing is clicked; the search is blocked with ``CONSENT_WALL``."""
    probe: dict[str, object] = {
        "consent_form": True,
        "controls": [{"index": 0, "text": "すべて同意"}, {"index": 1, "text": "すべて拒否"}],
    }
    result, _, launcher = await _run([_search(probes=[probe])])
    assert result.block is not None and result.block.kind is BlockKind.CONSENT_WALL
    assert result.places == ()
    assert _search_page(launcher).clicks == []


async def test_consent_page_rerendered_before_the_click_is_a_wall() -> None:
    """The control at the chosen index changed before the click: no click, a ``CONSENT_WALL``."""
    probe = {"consent_form": True, "controls": [
        {"index": 0, "text": "Accept all"}, {"index": 1, "text": "Reject all"}]}  # fmt: skip
    rerendered = [[{"index": 0, "text": "Accept all"}, {"index": 1, "text": "Accept all"}]]
    script = _search(probes=[probe])
    script.click_controls = rerendered
    result, _, launcher = await _run([script])
    assert result.block is not None and result.block.kind is BlockKind.CONSENT_WALL
    assert _search_page(launcher).clicks == []


async def test_page_closed_on_cancel() -> None:
    rig = make_rig()
    manager, launcher = make_manager(rig, [_search(metrics=[])])
    task = asyncio.create_task(BrowserCollector(rig.deps, manager).collect(make_query()))
    for _ in range(20):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    page = _search_page(launcher)
    assert page.closed


async def test_aborted_context_returns_cancelled() -> None:
    result, _, _ = await _run([_search(closed=True)])
    assert "cancelled" in result.warnings
    assert result.block is None
    assert not result.saturated


async def test_language_forced_warning() -> None:
    result, _, launcher = await _run([_search()], language="de")
    assert "language_forced:en" in result.warnings
    assert _search_page(launcher).gotos[0].endswith("?hl=en")


LIMITED_TEMPLATE = "search_state_austin_headless_limited.txt"


async def test_limited_view_is_a_warning_only() -> None:
    """Decision (a): a limited view warns and returns every place; Chrome is never relaunched."""
    limited = search_body(synth_records(12, template=LIMITED_TEMPLATE))
    first = _search(states=[limited], metrics=[feed(500, 12)])
    result, _, launcher = await _run([first, _search()])
    assert len(launcher.browsers) == 1
    assert not any(w.startswith("limited_view:relaunched") for w in result.warnings)
    assert "limited_view" in result.warnings
    assert len(result.places) == 12
    assert result.block is None
    assert _search_page(launcher).gotos == [maps_search_url(make_query(), language="en")]


async def test_a_limited_view_never_closes_a_sibling_search() -> None:
    """Nothing in a limited view may close the context of a search running beside it."""
    limited = search_body(synth_records(12, template=LIMITED_TEMPLATE))
    parked = asyncio.Event()
    growing = [feed(1000 * i, 20 * i) for i in range(1, 8)]
    slow = _search(gate=parked, metrics=growing)
    first = _search(states=[limited], metrics=[feed(500, 12)], on_close=lambda _page: parked.set())
    rig = make_rig(MapsTuning(search_concurrency=2))
    manager, launcher = make_manager(rig, [first, slow, _search()])
    collector = BrowserCollector(rig.deps, manager)
    limited_run = asyncio.create_task(collector.collect(make_query()))
    sibling = asyncio.create_task(collector.collect(make_query(keyword="tea room")))
    theirs, ours = await asyncio.gather(sibling, limited_run)
    assert "cancelled" not in theirs.warnings
    assert len(theirs.places) == 20
    assert theirs.block is None
    assert len(launcher.browsers) == 1
    assert len(ours.places) == 12
    assert "limited_view" in ours.warnings


async def test_empty_guard_control_in_browser() -> None:
    tuning = MapsTuning(empty_streak_limit=1)
    rig = make_rig(tuning)
    good, empty, control = _search(), _search(metrics=[], states=[empty_body()]), _search()
    manager, _ = make_manager(rig, [good, empty, control])
    collector = BrowserCollector(rig.deps, manager)
    assert (await collector.collect(make_query())).block is None
    result = await collector.collect(make_query(keyword="nothing here"))
    assert result.block is None
    assert "empty_control_passed" in result.warnings
    assert rig.limiter.count("google.search") == 1


async def test_empty_cells_stay_blocked_after_a_failed_control_in_browser() -> None:
    """Decision (d): after a failed control search the next empty cell is re-checked at once and
    stays a block until a control search passes."""
    rig = make_rig(MapsTuning(empty_streak_limit=2))

    def empty() -> PageScript:
        return _search(metrics=[], states=[empty_body()])  # one more empty cell

    def thin() -> PageScript:
        return _search(metrics=[], states=[state_of(2)])  # a control search that comes back thin

    scripts = [_search(), empty(), empty(), thin(), empty(), thin(), empty(), _search()]
    manager, _ = make_manager(rig, scripts)
    collector = BrowserCollector(rig.deps, manager)
    assert (await collector.collect(make_query())).block is None  # the control query to re-issue
    first = await collector.collect(make_query())
    assert (first.block, first.warnings) == (None, ("empty_cell",))  # the first empty is clean
    second = await collector.collect(make_query())  # the second runs the control: it is thin
    assert second.block is not None and second.block.detail == "control_failed"
    third = await collector.collect(make_query())  # latched: re-checked right away
    assert third.block is not None and third.block.detail == "control_failed"
    fourth = await collector.collect(make_query())  # the control passes: unlatched
    assert fourth.block is None and "empty_control_passed" in fourth.warnings


async def test_branch_d_skips_known_and_reads_rest() -> None:
    covered = "https://www.google.com/maps/place/x/data=!19sChIJfake000000000000000000"
    fresh = [f"https://www.google.com/maps/place/n{i}/data=!1s0x9:0x{i}?authuser=0" for i in (1, 2)]
    search = _search(links=[covered, *fresh])
    places = [PageScript(states=[state_of(1, start=100 + i)], probes=[NOT_PRESENT]) for i in (1, 2)]
    tuning = MapsTuning(scroll_data_source="links")
    result, rig, launcher = await _run([search, *places], tuning)
    assert len(result.places) == 22
    assert rig.limiter.count("google.detail") == 2
    opened = list(launcher.browsers[0].contexts[1].pages[1:])
    assert [p.gotos[0] for p in opened] == [f + "&hl=en" for f in fresh]
    links = {p.maps_url for p in result.places if p.source is PlaceSource.PLACE_STATE}
    assert links == {f.split("?")[0] for f in fresh}


async def test_another_origin_is_where_the_collector_searches_and_captures() -> None:
    """Under a configured origin the search page and its captured answers live there, and an
    answer from Google itself is not one of them."""

    def fake_batch(start: int, count: int = 20) -> list[FakeResponse]:
        url = f"{FAKE}/search?tbm=map&authuser=0&hl=en&q=coffee&ech={start}"
        return [FakeResponse(url, 200, search_body(synth_records(count, start=start)))]

    script = _search(
        metrics=[feed(1000, 20), feed(2000, 40), feed(3000, 60), feed(3100, 65, end=True)],
        responses_on_scroll=[fake_batch(20), fake_batch(40), fake_batch(60, 5)],
    )
    rig = make_rig()
    manager, launcher = make_manager(rig, [script])
    result = await BrowserCollector(rig.deps, manager, origin=FAKE).collect(make_query())
    assert (len(result.places), result.block, result.pages_fetched) == (65, None, 4)
    assert _search_page(launcher).gotos == [
        maps_search_url(make_query(), language="en", origin=FAKE)
    ]

    rig = make_rig()
    manager, _ = make_manager(
        rig, [_search(metrics=[feed(1000, 20)], responses_on_scroll=[_batch(20)])]
    )
    result = await BrowserCollector(rig.deps, manager, origin=FAKE).collect(make_query())
    assert (len(result.places), result.pages_fetched) == (20, 1)  # the state only: Google ignored


async def test_branch_d_opens_place_links_on_the_configured_origin() -> None:
    fresh = [f"https://www.google.com/maps/place/n{i}/data=!1s0x9:0x{i}" for i in (1, 2)]
    search = _search(links=fresh)
    places = [PageScript(states=[state_of(1, start=100 + i)], probes=[NOT_PRESENT]) for i in (1, 2)]
    rig = make_rig(MapsTuning(scroll_data_source="links"))
    manager, launcher = make_manager(rig, [search, *places])
    result = await BrowserCollector(rig.deps, manager, origin=FAKE).collect(make_query())
    assert len(result.places) == 22
    gotos = [goto for page in launcher.browsers[0].contexts[1].pages for goto in page.gotos]
    assert all(goto.startswith(FAKE) for goto in gotos), gotos
    moved = [FAKE + link[len("https://www.google.com") :] for link in fresh]
    opened = [p.gotos[0] for p in launcher.browsers[0].contexts[1].pages[1:]]
    assert opened == [link + "?hl=en" for link in moved]  # the links carry no query of their own
    stored = {p.maps_url for p in result.places if p.source is PlaceSource.PLACE_STATE}
    assert stored == set(moved)


async def test_branch_d_budget_exhausted_warns() -> None:
    fresh = [f"https://www.google.com/maps/place/n{i}/data=!1s0x9:0x{i}" for i in (1, 2, 3)]
    rig = make_rig(MapsTuning(scroll_data_source="links", collect_budget_s=1.0))
    script = _search(links=fresh, on_state=lambda _page: rig.clock.advance(2.0))
    manager, _ = make_manager(rig, [script])
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert "incomplete:place_pages:3" in result.warnings


def _fresh_links(count: int) -> list[str]:
    return [
        f"https://www.google.com/maps/place/n{i}/data=!1s0x9:0x{i}" for i in range(1, count + 1)
    ]


def _place_pages(count: int) -> list[PageScript]:
    """Place pages whose states hold ``count`` records unknown to the search state."""
    return [
        PageScript(states=[state_of(1, start=100 + i)], probes=[NOT_PRESENT]) for i in range(count)
    ]


async def test_links_harvest_stops_at_max_results() -> None:
    """02 §4.3 step 6 in links mode: once the budget is met no more place page is opened."""
    collector, rig, _ = _links_rig(
        *_place_pages(3), links=_fresh_links(3), place_page_concurrency=1
    )
    result = await collector.collect(make_query(max_results=3, saturation_threshold=1))
    assert len(result.places) == 3  # two from the state, one place page
    assert rig.limiter.count("google.detail") == 1
    assert not result.saturated  # a MAX_RESULTS stop is never a saturated cell


async def test_links_harvest_is_skipped_after_a_max_results_stop() -> None:
    """The state alone already met the budget: the harvest must not open a single place page."""
    collector, rig, _ = _links_rig(*_place_pages(3), links=_fresh_links(3))
    result = await collector.collect(make_query(max_results=1, saturation_threshold=1))
    assert len(result.places) == 2
    assert rig.limiter.count("google.detail") == 0
    assert not result.saturated


async def test_links_harvest_cut_by_the_budget_is_incomplete_and_never_saturated() -> None:
    """The scroll reached the end of the list; the budget ended before the place pages were
    read. That is no natural end of the list."""
    script = _search(
        states=[state_of(2)],
        # The sighting, a first scroll, then the end marker: it shows after a settle wait,
        # by which time the 1 s budget has passed.
        metrics=[feed(100, 3), feed(100, 3), feed(100, 3, end=True)],
        links=_fresh_links(3),
    )
    rig = make_rig(MapsTuning(scroll_data_source="links", collect_budget_s=1.0))
    manager, _ = make_manager(rig, [script])
    result = await BrowserCollector(rig.deps, manager).collect(make_query(saturation_threshold=1))
    assert not result.saturated
    assert "incomplete:place_pages:3" in result.warnings
    assert "incomplete:collect_budget" in result.warnings


async def test_branch_d_failed_and_blocked_pages() -> None:
    fresh = [f"https://www.google.com/maps/place/n{i}/data=!1s0x9:0x{i}" for i in (1, 2, 3)]
    failing = PageScript(states=[None], probes=[NOT_PRESENT])
    blocked = PageScript(url_after_goto=SORRY, probes=[NOT_PRESENT])
    tuning = MapsTuning(scroll_data_source="links", place_page_concurrency=1)
    result, _, _ = await _run([_search(links=fresh), failing, failing, blocked], tuning)
    assert "place_page_failed:1" in result.warnings
    assert result.block is not None and result.block.kind is BlockKind.UNUSUAL_TRAFFIC
    assert result.block.target == "google.detail"


def _links_rig(
    *place_scripts: PageScript, links: Sequence[str], **tuning: object
) -> tuple[BrowserCollector, Rig, FakeLauncher]:
    """A links-mode collector whose search page shows ``state_of(2)`` and the given links."""
    rig = make_rig(MapsTuning(scroll_data_source="links", **tuning))  # type: ignore[arg-type]
    search = _search(states=[state_of(2)], metrics=[feed(100, 3)], links=list(links))
    manager, launcher = make_manager(rig, [search, *place_scripts])
    return BrowserCollector(rig.deps, manager), rig, launcher


CLOSED_LINK = "https://www.google.com/maps/place/X/data=!4m2!3m1!1s0x1:0x2"


async def test_closed_place_page_is_cancelled_with_what_was_gathered() -> None:
    """A page that is already closed inside the harvest's task group is an abort, not an error."""
    collector, _, _ = _links_rig(PageScript(closed=True, probes=[NOT_PRESENT]), links=[CLOSED_LINK])
    result = await collector.collect(make_query())
    assert result.block is None
    assert result.warnings == ("cancelled",)
    assert not result.saturated
    assert len(result.places) == 2  # the search state's records


async def test_page_closed_mid_read_keeps_its_sibling_result() -> None:
    """One place page closed while the task group runs: the other page's place is kept."""
    links = [f"https://www.google.com/maps/place/n{i}/data=!1s0x9:0x{i}" for i in (1, 2)]
    slow = PageScript(states=[None, state_of(1, start=100)], probes=[NOT_PRESENT])
    manager: FakeLauncher

    def close_slow(_page: ScriptedPage) -> None:
        session_pages = manager.browsers[0].contexts[1].pages
        session_pages[1].abort()  # the first place page, still waiting for its state

    quick = PageScript(states=[state_of(1, start=101)], probes=[NOT_PRESENT], on_state=close_slow)
    collector, _, launcher = _links_rig(slow, quick, links=links)
    manager = launcher
    result = await collector.collect(make_query())
    assert result.block is None
    assert "cancelled" in result.warnings
    assert len(result.places) == 3  # two from the state, plus the page that finished reading
    assert any(p.name == "Fixture Place 101" for p in result.places)


async def test_place_page_format_changed_propagates_bare() -> None:
    """``FormatChanged`` from ``parse_place`` leaves the task group as the bare exception."""
    big = ")]}'\n[" + '"x",' * 40_000 + "null]"
    collector, _, _ = _links_rig(
        PageScript(states=[big], probes=[NOT_PRESENT]), links=[CLOSED_LINK]
    )
    with pytest.raises(FormatChanged):
        await collector.collect(make_query())


async def test_cancel_during_harvest_stays_a_cancelled_error() -> None:
    gate = asyncio.Event()
    parked = PageScript(gate=gate, states=[state_of(1, start=100)], probes=[NOT_PRESENT])
    collector, _, _ = _links_rig(parked, links=[CLOSED_LINK])
    task = asyncio.create_task(collector.collect(make_query()))
    for _ in range(50):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_aborted_search_does_not_vouch_for_the_proxy() -> None:
    """A search aborted under us says nothing about its proxy: no report at all."""
    proxy = Proxy(url=SecretStr("http://u:p@proxy.example:8080"), scheme="http", label="p1")
    rig = make_rig(proxies=[proxy])
    manager, _ = make_manager(rig, [_search(closed=True)])
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert "cancelled" in result.warnings
    assert rig.proxies.reports == []
