"""Regression tests for the minor review findings on navigation, the collect budget, the scroll
stop order and the place-page harvest. Each test fails on the code before its fix.
"""

from datetime import timedelta

import pytest

from leadatlas.domain import BlockKind, CollectResult
from leadatlas.maps.browser import BudgetSpentError
from leadatlas.maps.browser_collector import BrowserCollector
from leadatlas.maps.detail import GoogleDetailEnricher
from leadatlas.maps.empty_guard import ControlOutcome, EmptyGuard
from leadatlas.maps.page_reader import StateReader
from leadatlas.maps.tuning import MapsTuning
from leadatlas.maps.urls import maps_search_url
from tests.fakes.google_server import empty_body
from tests.unit.maps.collector_support import (
    PageScript,
    Rig,
    ScriptedPage,
    ScriptedTransport,
    feed,
    make_manager,
    make_query,
    make_rig,
    state_of,
)
from tests.unit.maps.test_browser_collector import (
    NOT_PRESENT,
    _batch,
    _fresh_links,
    _links_rig,
    _place_pages,
    _run,
    _search,
    _search_page,
)
from tests.unit.maps.test_detail import NEEDED, _listing

# ---------------------------------------------------------------- connection failures


async def test_failed_navigation_is_a_connection_block_after_one_retry() -> None:
    result, _, _ = await _run([_search(nav_failures=1)])
    assert result.block is None
    result, _, launcher = await _run([_search(nav_failures=2)])
    assert result.block is not None
    assert (result.block.kind, result.block.detail) == (BlockKind.CONNECTION, "navigation_failed")
    assert len(_search_page(launcher).gotos) == 2


async def test_detail_place_page_connection_failure_is_a_connection_block() -> None:
    rig = make_rig()
    manager, _ = make_manager(rig, [PageScript(nav_failures=2)])
    enricher = GoogleDetailEnricher(rig.deps, ScriptedTransport(), manager)
    result = await enricher.enrich(_listing(rig), NEEDED)
    assert result.block is not None and result.block.kind is BlockKind.CONNECTION


async def test_failed_place_page_navigation_skips_the_place() -> None:
    broken = PageScript(nav_failures=2, probes=[NOT_PRESENT])
    collector, _, _ = _links_rig(broken, links=_fresh_links(1))
    result = await collector.collect(make_query())
    assert result.block is None
    assert "place_page_failed:1" in result.warnings


# ---------------------------------------------------------------- collect budget


async def _collect(rig: Rig, *scripts: PageScript) -> tuple[CollectResult, ScriptedPage]:
    manager, launcher = make_manager(rig, list(scripts))
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    return result, _search_page(launcher)


async def test_navigation_timeout_is_cut_to_what_is_left_of_the_budget() -> None:
    rig = make_rig(MapsTuning(collect_budget_s=5.0))
    _, page = await _collect(rig, _search())
    assert page.timeouts == [5.0]


async def test_anemic_state_is_not_reloaded_once_the_budget_is_spent() -> None:
    rig = make_rig(MapsTuning(collect_budget_s=1.0))
    script = _search(states=[empty_body()], on_state=lambda _page: rig.clock.advance(2.0))
    result, page = await _collect(rig, script)
    assert page.gotos == [maps_search_url(make_query(), language="en")]
    assert result.block is None
    assert "incomplete:collect_budget" in result.warnings


async def test_navigation_ended_by_the_budget_is_incomplete_not_a_timeout_block() -> None:
    rig = make_rig(MapsTuning(collect_budget_s=1.0))
    script = _search(nav_timeouts=2, on_goto=lambda: rig.clock.advance(1.0))
    result, page = await _collect(rig, script)
    assert len(page.gotos) == 1  # no retry once the budget is over
    assert result.block is None
    assert result.warnings == ("incomplete:collect_budget",)


async def test_state_reload_timeout_is_cut_to_the_deadline() -> None:
    rig = make_rig(MapsTuning(state_wait_s=1.0))
    page = ScriptedPage(PageScript(states=[None]))
    reader = StateReader(rig.clock, rig.deps.tuning)
    await reader.read(page, whole=False, deadline=rig.clock.now() + timedelta(seconds=3))
    assert page.timeouts == [2.0]  # 3 s of budget, 1 s of it spent on the first wait


async def test_place_pages_cut_by_the_budget_are_unread_not_failed() -> None:
    rig = make_rig(
        MapsTuning(scroll_data_source="links", collect_budget_s=60.0, place_page_concurrency=1)
    )
    search = _search(states=[state_of(2)], metrics=[feed(100, 3)], links=_fresh_links(3))
    slow = PageScript(nav_timeouts=1, on_goto=lambda: rig.clock.advance(60.0))
    manager, _ = make_manager(rig, [search, slow])
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert result.block is None
    assert "incomplete:place_pages:3" in result.warnings
    assert "incomplete:collect_budget" in result.warnings
    assert not any(w.startswith("place_page_failed") for w in result.warnings)
    assert rig.limiter.count("google.detail") == 1


async def test_control_search_cut_by_the_budget_is_no_verdict() -> None:
    """The control never loaded because the budget ended: neither a block nor an empty cell."""
    rig = make_rig(MapsTuning(collect_budget_s=60.0, empty_streak_limit=1, feed_wait_s=0.1))
    good = _search()
    empty = _search(states=[empty_body()], metrics=[])
    control = PageScript(nav_timeouts=2, on_goto=lambda: rig.clock.advance(60.0))
    manager, _ = make_manager(rig, [good, empty, control])
    collector = BrowserCollector(rig.deps, manager)
    await collector.collect(make_query())
    result = await collector.collect(make_query())
    assert result.block is None
    assert result.warnings == ("incomplete:collect_budget",)


async def test_a_control_without_a_verdict_is_run_again_for_the_next_empty() -> None:
    rig = make_rig()
    guard = EmptyGuard(limit=2, clock=rig.clock, target="google.search")
    await guard.record_page0(make_query(), 20)
    calls: list[int] = []

    async def control(_good: object) -> ControlOutcome:
        calls.append(1)
        if len(calls) == 1:
            raise BudgetSpentError
        return 20, None

    await guard.judge_empty(control)
    with pytest.raises(BudgetSpentError):
        await guard.judge_empty(control)
    await guard.judge_empty(control)
    assert len(calls) == 2


# ---------------------------------------------------------------- stop order and result budget


@pytest.mark.parametrize(
    ("metrics", "batches", "max_results"),
    [
        ([feed(1000, 20), feed(1000, 20, end=True)], [], 20),
        ([feed(1000, 20)], [[], _batch(20)], 30),  # met on the scroll that ends the list
    ],
    ids=["end_marker", "unchanged"],
)
async def test_a_natural_end_wins_over_max_results(
    metrics: list[dict[str, object]], batches: list[list[object]], max_results: int
) -> None:
    """02 §4.3 steps 3 and 4 come before step 6: the list ended, so a long one is saturated."""
    script = _search(metrics=metrics, responses_on_scroll=batches)
    result, _, _ = await _run(
        [script],
        MapsTuning(scroll_unchanged_limit=1),
        max_results=max_results,
        saturation_threshold=1,
    )
    assert result.saturated  # a MAX_RESULTS stop is never saturated


@pytest.mark.parametrize(("max_results", "pages"), [(3, 1), (5, 3)])
async def test_links_harvest_chunk_is_sized_to_what_remains(max_results: int, pages: int) -> None:
    collector, rig, _ = _links_rig(
        *_place_pages(6), links=_fresh_links(6), place_page_concurrency=2
    )
    result = await collector.collect(make_query(max_results=max_results, saturation_threshold=1))
    assert len(result.places) == max_results
    assert rig.limiter.count("google.detail") == pages


async def test_a_latched_anomaly_survives_a_control_cut_by_the_budget() -> None:
    rig = make_rig()
    guard = EmptyGuard(limit=1, clock=rig.clock, target="google.search")
    await guard.record_page0(make_query(), 20)

    async def thin(_good: object) -> ControlOutcome:
        return 0, None

    async def cut(_good: object) -> ControlOutcome:
        raise BudgetSpentError

    assert (await guard.judge_empty(thin)).block is not None
    judged = await guard.judge_empty(cut)
    assert judged.block is not None and judged.block.kind is BlockKind.EMPTY_ANOMALY


async def test_a_refusal_on_the_anemic_state_reload_is_a_block() -> None:
    def refuse_next(page: object) -> None:
        page.script.status = 429  # type: ignore[attr-defined]

    script = _search(states=[empty_body()], metrics=[feed(1000, 20)], on_state=refuse_next)
    result, _, _ = await _run([script])
    assert result.block is not None and result.block.kind is BlockKind.HTTP_429
