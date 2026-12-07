"""The wait loops of the page readers hold on the injected clock, whatever one read costs.

In Chrome one ``evaluate`` may take up to the adapter's cap; a loop that only added up its
sleeps would wait far longer than ``maps_feed_wait_s`` / ``maps_state_wait_s`` and the rest.
"""

from datetime import datetime, timedelta

from leadatlas.maps.consent import ConsentHandler, ConsentOutcome
from leadatlas.maps.gathered import Gathered
from leadatlas.maps.page_reader import FeedKind, StateReader, wait_for_feed
from leadatlas.maps.saturation import StopCause
from leadatlas.maps.scroll_driver import ScrollDriver
from leadatlas.maps.tuning import (
    CONSENT_LEAVE_WAIT_S,
    CONSENT_POLL_S,
    FEED_POLL_S,
    STATE_POLL_S,
    MapsTuning,
)
from tests.unit.maps.collector_support import (
    PageScript,
    Rig,
    ScriptedPage,
    feed,
    make_query,
    make_rig,
)

SLOW_READ_S = 0.5
"""What one script evaluation costs on the fake clock."""
CONSENT_URL = "https://consent.google.com/ml?continue=https://www.google.com/maps"


def _slow_page(rig: Rig, script: PageScript) -> ScriptedPage:
    """A page whose every read takes ``SLOW_READ_S`` of (fake) time."""
    script.on_evaluate = lambda: rig.clock.advance(SLOW_READ_S)
    return ScriptedPage(script)


def _elapsed(rig: Rig, started: datetime) -> float:
    return (rig.clock.now() - started).total_seconds()


async def test_state_wait_holds_when_reads_are_slow() -> None:
    """``maps_state_wait_s`` is the whole wait, not the sum of the sleeps between reads."""
    rig = make_rig(MapsTuning(state_wait_s=1.0))
    page = _slow_page(rig, PageScript(states=[None]))
    started = rig.clock.now()
    assert await StateReader(rig.clock, rig.deps.tuning).poll(page, whole=False) is None
    assert _elapsed(rig, started) <= 1.0 + SLOW_READ_S


async def test_feed_wait_holds_when_reads_are_slow() -> None:
    rig = make_rig(MapsTuning(feed_wait_s=1.0))
    page = _slow_page(rig, PageScript(metrics=[]))  # no feed, no redirect, no block
    started = rig.clock.now()
    wait = await wait_for_feed(page, rig.clock, rig.deps.tuning, 200)
    assert wait.kind is FeedKind.NOTHING
    assert _elapsed(rig, started) <= 1.0 + SLOW_READ_S + FEED_POLL_S


async def test_settle_wait_holds_when_reads_are_slow() -> None:
    """``maps_scroll_settle_ms`` bounds the settle poll of one scroll, reads included."""
    tuning = MapsTuning(scroll_settle_ms=1000, scroll_unchanged_limit=1)
    rig = make_rig(tuning)
    page = _slow_page(rig, PageScript(metrics=[feed(100, 20)]))
    started = rig.clock.now()
    deadline = started + timedelta(seconds=300)
    cause, block = await ScrollDriver(rig.deps).run(page, None, Gathered(), make_query(), deadline)
    assert (cause, block) == (StopCause.UNCHANGED, None)
    # one read before the loop, one per scroll (two), and a settle that gives up at 1 s
    assert _elapsed(rig, started) <= 4 * SLOW_READ_S + 0.25 + 1.0


async def test_consent_wait_holds_when_reads_are_slow() -> None:
    """The 10 s wait for the page to leave consent counts its probes too."""
    rig = make_rig()
    probe = {"consent_form": True, "controls": [{"index": 0, "text": "Reject all"}]}
    page = _slow_page(rig, PageScript(probes=[probe]))
    page.set_url(CONSENT_URL)
    started = rig.clock.now()
    assert await ConsentHandler(rig.clock).handle(page) is ConsentOutcome.WALL
    probe_and_click = 2 * SLOW_READ_S
    assert (
        _elapsed(rig, started)
        <= probe_and_click + CONSENT_LEAVE_WAIT_S + CONSENT_POLL_S + SLOW_READ_S
    )


async def test_state_wait_never_passes_the_deadline_it_was_given() -> None:
    """A wait also ends at the deadline of the whole search when that is sooner."""
    rig = make_rig(MapsTuning(state_wait_s=60.0))
    page = ScriptedPage(PageScript(states=[None]))
    started = rig.clock.now()
    reader = StateReader(rig.clock, rig.deps.tuning)
    deadline = started + timedelta(seconds=1.0)
    assert await reader.read(page, whole=False, deadline=deadline) is None
    assert _elapsed(rig, started) <= 1.0 + STATE_POLL_S
    assert page.reloads == 0  # no reload once the budget is over
