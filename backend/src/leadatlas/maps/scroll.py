"""Scroll state machine: pure decisions about when a result feed is done (02-maps.md §4.3).

Three independent natural ends (end marker, unchanged feed, no new places) plus time,
iteration and budget caps, so the loop ends even when the end marker changes wording.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from leadatlas.maps.page_reader import FeedMetrics
from leadatlas.maps.saturation import StopCause
from leadatlas.maps.tuning import (
    FEED_WITHOUT_CARDS_ITERATIONS,
    NO_NEW_BATCHES,
    NO_NEW_MIN_NEW,
    SCROLL_BACKOFF_FACTOR,
    SCROLL_BACKOFF_MAX_S,
    SCROLL_BACKOFF_START_S,
    MapsTuning,
)


class ScrollAnomaly(StrEnum):
    """A stop that is a block rather than an end (02 §4.3 step 8)."""

    FEED_WITHOUT_CARDS = "feed_without_cards"


type ScrollStop = StopCause | ScrollAnomaly


@dataclass(slots=True)
class ScrollState:
    """Counters of one scroll loop. ``deadline`` is the collect budget's end."""

    tuning: MapsTuning
    deadline: datetime
    cards_seen: bool = False
    """Whether the feed showed a card before the loop started (02 §4.3 step 8)."""
    started_at: datetime | None = None
    iterations: int = 0
    unchanged: int = 0
    failed_reads: int = 0
    """Iterations that ended without a reading of the feed (a failed read, or the feed is gone)."""
    backoff_s: float = SCROLL_BACKOFF_START_S
    low_batches: int = 0
    last: FeedMetrics | None = field(default=None)

    def before(self, now: datetime) -> StopCause | None:
        """Checks before an iteration: budget, time cap from the first scroll, iteration cap.

        The budget has its own cause: unlike the scroll caps it never means the list is long.
        """
        if now >= self.deadline:
            return StopCause.BUDGET
        if self.started_at is None:
            self.started_at = now
        elif (now - self.started_at).total_seconds() >= self.tuning.scroll_time_cap_s:
            return StopCause.TIME_CAP
        if self.iterations >= self.tuning.scroll_max_iterations:
            return StopCause.ITERATION_CAP
        return None

    def grew(self, metrics: FeedMetrics) -> bool:
        """Whether the feed grew since the last iteration."""
        last = self.last
        return last is None or metrics.height > last.height or metrics.cards > last.cards

    def after(self, metrics: FeedMetrics) -> ScrollStop | None:
        """Decisions after one scroll and its settle wait."""
        self.iterations += 1
        grew = self.grew(metrics)
        self.last = metrics
        if metrics.cards > 0:
            self.cards_seen = True
        elif self.feed_without_cards(metrics):
            return ScrollAnomaly.FEED_WITHOUT_CARDS
        if not metrics.feed:
            self.failed_reads += 1
        if metrics.end_marker:
            return StopCause.END_MARKER
        if grew:
            self.unchanged = 0
            self.backoff_s = SCROLL_BACKOFF_START_S
            return None
        self.unchanged += 1
        if self.unchanged >= self.tuning.scroll_unchanged_limit:
            return StopCause.UNCHANGED
        return None

    def feed_without_cards(self, metrics: FeedMetrics) -> bool:
        """02 §4.3 step 8: the feed is there, never showed a card, and three scrolls are done.

        A reading without a feed is a failed read (or the feed is gone), which proves nothing
        about Google refusing us; a feed that had cards and lost them is not "without cards".
        """
        return (
            metrics.feed
            and not self.cards_seen
            and self.iterations >= FEED_WITHOUT_CARDS_ITERATIONS
        )

    def take_backoff(self) -> float:
        """The extra wait after an unchanged reading; grows by x1.5 up to 2 s."""
        wait = self.backoff_s
        self.backoff_s = min(self.backoff_s * SCROLL_BACKOFF_FACTOR, SCROLL_BACKOFF_MAX_S)
        return wait

    def batches(self, new_per_batch: list[int]) -> StopCause | None:
        """Branch N: 3 consecutive captured batches that each add fewer than 2 new places."""
        for new in new_per_batch:
            self.low_batches = self.low_batches + 1 if new < NO_NEW_MIN_NEW else 0
        return StopCause.NO_NEW if self.low_batches >= NO_NEW_BATCHES else None
