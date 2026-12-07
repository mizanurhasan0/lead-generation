"""Regression tests for the R1 independent review (majors 1 to 3).

Each test fails on the code before its fix and passes after it.
"""

from leadatlas.maps.browser_collector import BrowserCollector
from leadatlas.maps.tuning import MapsTuning
from tests.fakes.google_server import empty_body
from tests.unit.maps.collector_support import (
    PageScript,
    feed,
    make_manager,
    make_query,
    make_rig,
)
from tests.unit.maps.test_browser_collector import NOT_PRESENT, _links_rig, _run, _search

CONSENT = {"consent_form": True, "controls": [{"index": 0, "text": "Reject all"}]}
EVIL = "https://evil.example/maps/place/X/data=!1s0x1:0x2"


async def test_failed_reload_navigation_is_a_block_not_an_empty_cell() -> None:
    """Spec 02 4.2 step 2 and 8.3: a navigation timeout is a block. A reload that times out
    twice must not look like a clean empty cell."""

    def arm(page: object) -> None:
        page.script.nav_timeouts = 2  # type: ignore[attr-defined]

    script = _search(states=[empty_body()], metrics=[feed(1000, 20)], on_state=arm)
    result, _, _ = await _run([script])
    assert result.block is not None
    assert result.block.kind.value == "timeout"


async def test_budget_ended_consent_wait_is_incomplete_not_a_consent_block() -> None:
    """README 'Collect budget': a wait ended by the budget is incomplete, never a block."""
    rig = make_rig(MapsTuning(collect_budget_s=1.0))
    script = _search(
        probes=[CONSENT, NOT_PRESENT], states=[None], on_evaluate=lambda: rig.clock.advance(1.0)
    )
    manager, _ = make_manager(rig, [script])
    result = await BrowserCollector(rig.deps, manager).collect(make_query())
    assert result.block is None
    assert "incomplete:collect_budget" in result.warnings


async def test_feed_href_off_the_maps_hosts_is_never_opened() -> None:
    """A feed link to another host must not be navigated to (checklist 6, security)."""
    place = PageScript(states=[None], probes=[NOT_PRESENT])
    collector, _, launcher = _links_rig(place, links=[EVIL])
    await collector.collect(make_query())
    gotos = [u for b in launcher.browsers for c in b.contexts for p in c.pages for u in p.gotos]
    assert all("evil.example" not in u for u in gotos)
