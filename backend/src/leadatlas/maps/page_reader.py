"""Reading a Maps page: block check, state blob, feed wait (02-maps.md §4.2, §4.5, §8.2).

Every wait in here is measured on the injected ``Clock``, the time a read takes included, so
``maps_feed_wait_s`` and ``maps_state_wait_s`` are what they say whatever one ``evaluate``
costs in Chrome.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from leadatlas.domain import Clock
from leadatlas.maps.browser import MapsPage, NavigationError
from leadatlas.maps.page_scripts import FEED_METRICS, STATE_READER
from leadatlas.maps.signals import Verdict, classify_page
from leadatlas.maps.tuning import (
    BLOCK_SCAN_CHARS,
    FEED_BLOCK_CHECK_S,
    FEED_POLL_S,
    STATE_POLL_S,
    MapsTuning,
)
from leadatlas.maps.urls import is_place_url


@dataclass(frozen=True, slots=True)
class FeedMetrics:
    """One reading of the result feed (02 §4.3)."""

    feed: bool
    height: int
    cards: int
    end_marker: bool
    url: str


def parse_metrics(raw: object, fallback_url: str) -> FeedMetrics:
    """Read ``FEED_METRICS`` output; anything malformed reads as "no feed"."""
    if not isinstance(raw, Mapping):
        return FeedMetrics(False, 0, 0, False, fallback_url)
    height, cards, url = raw.get("height"), raw.get("cards"), raw.get("url")
    return FeedMetrics(
        feed=raw.get("feed") is True,
        height=height if isinstance(height, int) else 0,
        cards=cards if isinstance(cards, int) else 0,
        end_marker=raw.get("end_marker") is True,
        url=url if isinstance(url, str) else fallback_url,
    )


async def read_metrics(page: MapsPage, *, scroll: bool) -> FeedMetrics:
    """Probe the feed; with ``scroll`` first move it to the bottom."""
    return parse_metrics(await page.evaluate(FEED_METRICS, scroll), page.url)


async def page_verdict(page: MapsPage, status: int | None) -> Verdict | None:
    """02 §8.2 on the current page: markers in URL and HTML head, then the document status."""
    html = await page.content()
    return classify_page(page.url, html[:BLOCK_SCAN_CHARS], status)


class StateReader:
    """Polls ``APP_INITIALIZATION_STATE`` (02 §4.5): every 200 ms, one reload, poll again.

    Every wait is measured on ``clock``, reads included, and never passes ``deadline`` (the end
    of the whole search's budget) when one is given.
    """

    def __init__(self, clock: Clock, tuning: MapsTuning) -> None:
        self._clock = clock
        self._tuning = tuning

    async def poll(
        self, page: MapsPage, *, whole: bool, deadline: datetime | None = None
    ) -> str | None:
        """The state (``whole``) or its search payload once present; ``None`` after the wait."""
        end = wait_end(self._clock, self._tuning.state_wait_s, deadline)
        while True:
            value = await page.evaluate(STATE_READER, whole)
            if isinstance(value, str) and value:
                return value
            left = seconds_left(self._clock, end)
            if left <= 0:
                return None
            await self._clock.sleep(min(STATE_POLL_S, left))

    async def read(
        self, page: MapsPage, *, whole: bool, deadline: datetime | None = None
    ) -> str | None:
        """``poll``, then one reload and ``poll`` again (no reload once ``deadline`` has passed)."""
        state = await self.poll(page, whole=whole, deadline=deadline)
        if state is not None:
            return state
        left = seconds_left(
            self._clock, wait_end(self._clock, self._tuning.nav_timeout_s, deadline)
        )
        if left <= 0:
            return None
        try:
            await page.reload(timeout_s=left)
        except NavigationError:
            return None
        return await self.poll(page, whole=whole, deadline=deadline)


class FeedKind(StrEnum):
    """What appeared first after navigation (02 §4.2 step 5)."""

    FEED = "feed"
    PLACE = "place"
    BLOCK = "block"
    NOTHING = "nothing"


@dataclass(frozen=True, slots=True)
class FeedWait:
    """Outcome of waiting for the feed; ``verdict`` is set for ``BLOCK``."""

    kind: FeedKind
    metrics: FeedMetrics
    verdict: Verdict | None = None


async def wait_for_feed(
    page: MapsPage,
    clock: Clock,
    tuning: MapsTuning,
    status: int | None,
    deadline: datetime | None = None,
) -> FeedWait:
    """Poll every 150 ms for the feed or a place redirect; block markers every second.

    The wait is measured on ``clock``, reads included, and never passes ``deadline``.
    """
    end = wait_end(clock, tuning.feed_wait_s, deadline)
    since_check = FEED_BLOCK_CHECK_S
    while True:
        metrics = await read_metrics(page, scroll=False)
        if metrics.feed:
            return FeedWait(FeedKind.FEED, metrics)
        if is_place_url(metrics.url):
            return FeedWait(FeedKind.PLACE, metrics)
        if since_check >= FEED_BLOCK_CHECK_S:
            since_check = 0.0
            verdict = await page_verdict(page, status)
            if verdict is not None:
                return FeedWait(FeedKind.BLOCK, metrics, verdict)
        left = seconds_left(clock, end)
        if left <= 0:
            return FeedWait(FeedKind.NOTHING, metrics)
        slept = min(FEED_POLL_S, left)
        await clock.sleep(slept)
        since_check += slept


def wait_end(clock: Clock, limit_s: float, deadline: datetime | None) -> datetime:
    """When a wait of at most ``limit_s`` must end, never later than ``deadline``."""
    end = clock.now() + timedelta(seconds=limit_s)
    return end if deadline is None else min(end, deadline)


def seconds_left(clock: Clock, end: datetime) -> float:
    """Seconds until ``end`` on ``clock``; ``0.0`` once it has passed."""
    return max((end - clock.now()).total_seconds(), 0.0)
