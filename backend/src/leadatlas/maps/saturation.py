"""Why a search stopped, and whether that means the cell is saturated (02 §3.4, D:S1).

Shared by the fast and the browser collector. Google's per-search cap is not exact (S1: 145 in
Austin) and the list ends with an ordinary short page at the cap, so a natural end proves
exhaustion only below the threshold. Never saturated on a block, a budget or a cancellation,
and never when nothing returned lies inside the cell.
"""

from collections.abc import Iterable
from enum import StrEnum

from leadatlas.domain import Cell, Place


class StopCause(StrEnum):
    """Why one collect loop ended."""

    BLOCK = "block"
    MAX_RESULTS = "max_results"
    CANCELLED = "cancelled"
    EMPTY_PAGE = "empty_page"
    SHORT_PAGE = "short_page"
    NO_NEW = "no_new"
    PAGE_CAP = "page_cap"
    END_MARKER = "end_marker"
    UNCHANGED = "unchanged"
    TIME_CAP = "time_cap"
    ITERATION_CAP = "iteration_cap"
    SINGLE_PLACE = "single_place"
    BUDGET = "collect_budget"


NEVER_SATURATED = frozenset(
    {
        StopCause.BLOCK,
        StopCause.MAX_RESULTS,
        StopCause.CANCELLED,
        StopCause.SINGLE_PLACE,
        StopCause.BUDGET,
    }
)
"""Ends that say nothing about the length of the list (D:S1: never saturated on a block, a
budget or a cancellation)."""
SCROLL_CAPS = frozenset({StopCause.TIME_CAP, StopCause.ITERATION_CAP})
SUPPRESSED_OUTSIDE = "saturation_suppressed:outside_cell"
INCOMPLETE_SCROLL = "incomplete:scroll_cap"
INCOMPLETE_BUDGET = "incomplete:collect_budget"


def is_capped(*, unique: int, cause: StopCause, threshold: int) -> bool:
    """Whether the search hit a cap (ours or Google's), ignoring the in-cell guard."""
    if cause in NEVER_SATURATED:
        return False
    if cause is StopCause.PAGE_CAP:
        return True
    if cause in SCROLL_CAPS:
        return unique >= threshold // 2
    return unique >= threshold


def is_saturated(
    *, unique: int, in_cell: int, cause: StopCause, threshold: int, min_in_cell: int
) -> bool:
    """The rule of 01 §6 step 2: capped, and at least ``min_in_cell`` places inside the cell."""
    return is_capped(unique=unique, cause=cause, threshold=threshold) and in_cell >= min_in_cell


def count_in_cell(cell: Cell, places: Iterable[Place]) -> int:
    """Places whose location lies inside the cell's bbox; an unknown location is outside."""
    return sum(1 for p in places if p.location is not None and cell.bbox.contains(p.location))


def saturation(
    cell: Cell,
    places: tuple[Place, ...],
    cause: StopCause,
    *,
    threshold: int,
    min_in_cell: int,
) -> tuple[bool, tuple[str, ...]]:
    """``saturated`` for a finished search, plus the warnings that explain a "no"."""
    unique = len(places)
    capped = is_capped(unique=unique, cause=cause, threshold=threshold)
    in_cell = count_in_cell(cell, places)
    warnings: list[str] = []
    if cause is StopCause.BUDGET:
        warnings.append(INCOMPLETE_BUDGET)  # the budget cut the search: the list is not at its end
    if capped and in_cell < min_in_cell:
        warnings.append(SUPPRESSED_OUTSIDE)
    if cause in SCROLL_CAPS and not capped:
        warnings.append(INCOMPLETE_SCROLL)
    saturated = is_saturated(
        unique=unique, in_cell=in_cell, cause=cause, threshold=threshold, min_in_cell=min_in_cell
    )
    return saturated, tuple(warnings)
