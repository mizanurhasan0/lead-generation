"""Navigating a Maps page: the retry of 02 §4.2 step 2, bounded by the collect budget."""

from dataclasses import dataclass
from datetime import datetime

from leadatlas.domain import BlockKind, Clock
from leadatlas.maps.browser import (
    BudgetSpentError,
    MapsPage,
    NavigationFailedError,
    NavigationTimeoutError,
)
from leadatlas.maps.page_reader import seconds_left, wait_end

NAV_ATTEMPTS = 2
"""02 §4.2 step 2: a failed navigation is retried once, then becomes a block."""


@dataclass(frozen=True, slots=True)
class NavFailure:
    """The block a navigation that never answered stands for (02 §8.3)."""

    kind: BlockKind
    detail: str


TIMED_OUT = NavFailure(BlockKind.TIMEOUT, "navigation_timeout")
FAILED = NavFailure(BlockKind.CONNECTION, "navigation_failed")


async def goto_with_retry(
    page: MapsPage,
    url: str,
    *,
    clock: Clock,
    timeout_s: float,
    deadline: datetime | None = None,
) -> int | NavFailure | None:
    """The document status, or the failure left after the retry.

    No attempt starts or runs past ``deadline``. ``BudgetSpentError`` when the deadline is why
    there is no answer: it passed before an attempt, or while the last one timed out.
    """
    failure = TIMED_OUT
    for _ in range(NAV_ATTEMPTS):
        # Never hand 0 to the browser: Playwright reads it as "no timeout".
        left = seconds_left(clock, wait_end(clock, timeout_s, deadline))
        if left <= 0:
            raise BudgetSpentError
        try:
            return await page.goto(url, timeout_s=left)
        except NavigationTimeoutError:
            failure = TIMED_OUT
        except NavigationFailedError:
            failure = FAILED
    if failure is TIMED_OUT and deadline is not None and seconds_left(clock, deadline) <= 0:
        raise BudgetSpentError
    return failure
