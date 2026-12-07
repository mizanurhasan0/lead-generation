"""Detector of Google's "limited view" (02-maps.md section 9, S3, ADR-0003).

A headless-identified client gets ratings without review counts and only today's hours. The
detector is pure and runs on every collected batch; it never changes what is returned.
"""

from collections.abc import Sequence
from enum import StrEnum

from leadatlas.domain import Place


class LimitedView(StrEnum):
    """Verdict on one batch; the value is the warning code."""

    LIMITED = "limited_view"
    SUSPECTED = "limited_view_suspected"


def detect_limited_view(places: Sequence[Place], *, min_batch: int) -> LimitedView | None:
    """``LIMITED`` when no place has a review count but one has a rating; ``None`` below
    ``min_batch`` places (too few to prove anything)."""
    if len(places) < min_batch:
        return None
    no_counts = all(p.review_count is None for p in places)
    if no_counts and any(p.rating is not None for p in places):
        return LimitedView.LIMITED
    bare = sum(1 for p in places if p.rating is None and p.review_count is None)
    with_hours = [p.hours for p in places if p.hours is not None and len(p.hours) > 0]
    if bare >= min_batch or (with_hours and all(len(h) == 1 for h in with_hours)):
        return LimitedView.SUSPECTED
    return None
