"""Job and cell state rules (05-storage.md 6.1, 6.2; 01 §4.6). Pure, shared with the fakes."""

from collections.abc import Iterable

from leadatlas.domain.enums import CellStatus, JobStatus, StopReason, TruncationReason
from leadatlas.domain.errors import InvalidInput
from leadatlas.storage.mappers.text import ERROR_MAX, opt_text

ALLOWED_MOVES: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.PENDING: frozenset({JobStatus.RUNNING, JobStatus.CANCELLED, JobStatus.FAILED}),
    JobStatus.RUNNING: frozenset(
        {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED}
    ),
}
FINAL_STATUSES = frozenset(
    {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED}
)
UNFINISHED_STATUSES = frozenset({JobStatus.PENDING, JobStatus.RUNNING})
RESUMABLE_STATUSES = frozenset({JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED})
RESET_ON_RESUME = frozenset({CellStatus.BLOCKED, CellStatus.FAILED, CellStatus.RUNNING})

# Place field name -> business columns that must all be known for the field to count as known.
DETAIL_FIELD_COLUMNS: dict[str, tuple[str, ...]] = {
    "primary_category": ("primary_category",),
    "address": ("address_full",),
    "location": ("lat",),
    "phone_raw": ("phone_raw",),
    "website_url": ("website_url",),
    "rating": ("rating",),
    "review_count": ("review_count",),
    "price_level": ("price_level",),
    "hours": ("hours",),
    "status_text": ("status_text",),
    "plus_code": ("plus_code",),
    "timezone": ("timezone",),
    "description": ("description",),
    "maps_url": ("maps_url",),
    "reservation_url": ("reservation_url",),
    "order_url": ("order_url",),
    "menu_url": ("menu_url",),
    "thumbnail_url": ("thumbnail_url",),
}


def check_transition(
    expected: frozenset[JobStatus],
    to: JobStatus,
    stop_reason: StopReason | None,
    error: str | None,
) -> tuple[StopReason | None, str | None]:
    """Validate a ``transition`` call; return the stop reason and error to store.

    Raises ``InvalidInput`` when ``to`` is not reachable from every status in ``expected``,
    for ``PARTIAL`` without a stop reason and for ``FAILED`` without an error. ``CANCELLED``
    without a reason stores ``StopReason.CANCELLED``; other targets store neither.
    """
    if not expected:
        msg = "transition needs at least one expected status"
        raise InvalidInput(msg)
    illegal = sorted(str(s) for s in expected if to not in ALLOWED_MOVES.get(s, frozenset()))
    if illegal:
        msg = f"illegal job transition from {', '.join(illegal)} to {to}"
        raise InvalidInput(msg)
    if to is JobStatus.PARTIAL:
        if stop_reason is None:
            msg = "a partial job needs a stop_reason"
            raise InvalidInput(msg)
        return stop_reason, None
    if to is JobStatus.CANCELLED:
        return stop_reason or StopReason.CANCELLED, None
    if to is JobStatus.FAILED:
        stored_error = opt_text(error, ERROR_MAX)
        if stored_error is None:
            msg = "a failed job needs an error"
            raise InvalidInput(msg)
        return None, stored_error
    return None, None


def check_finish(status: CellStatus, truncated_reason: TruncationReason | None) -> None:
    """Validate a ``finish_cell`` call: ``RUNNING`` is no target; truncation only with ``DONE``."""
    if status is CellStatus.RUNNING:
        msg = "finish_cell cannot set RUNNING; use claim_next_cell"
        raise InvalidInput(msg)
    if truncated_reason is not None and status is not CellStatus.DONE:
        msg = f"truncated_reason is only allowed with DONE, not {status}"
        raise InvalidInput(msg)


def detail_columns(required: Iterable[str]) -> tuple[str, ...]:
    """Business columns behind the required ``Place`` field names; unknown names are rejected."""
    columns: list[str] = []
    for name in sorted(required):
        if name not in DETAIL_FIELD_COLUMNS:
            msg = f"unknown detail field {name!r}"
            raise InvalidInput(msg)
        columns.extend(DETAIL_FIELD_COLUMNS[name])
    return tuple(dict.fromkeys(columns))
