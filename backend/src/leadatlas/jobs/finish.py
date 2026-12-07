"""Pure finish rules: the final status of a run (06 A4.8) and the stored error text."""

import re
from dataclasses import dataclass

from leadatlas.domain import (
    CellStatus,
    GeocoderUnavailable,
    JobCounts,
    JobStatus,
    LocationNotFound,
    StopReason,
)

ERROR_MAX_CHARS = 300
UNFINISHED_ERROR = "invariant: unfinished cells without stop reason"
_USERINFO = re.compile(r"://[^/@\s]{1,512}@")
_SECRET_WORDS = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key)=\S{1,512}")


@dataclass(frozen=True, slots=True)
class FinalStatus:
    """What ``JobRepo.transition`` is called with at the end of a run."""

    status: JobStatus
    stop_reason: StopReason | None = None
    error: str | None = None


def final_status(  # noqa: PLR0911 - one return per row of the finish table
    first_reason: StopReason | None, *, cancelled: bool, counts: JobCounts
) -> FinalStatus:
    """The finish table of 06 A4.8, first match wins.

    ``cancelled`` wins over every other reason: a user cancel is never reported as
    ``PARTIAL`` or ``COMPLETED`` even when another stop was raised first.
    """
    if cancelled or first_reason is StopReason.CANCELLED:
        return FinalStatus(JobStatus.CANCELLED, StopReason.CANCELLED)
    if first_reason is not None:
        return FinalStatus(JobStatus.PARTIAL, first_reason)
    if counts.cell_count(CellStatus.BLOCKED):
        return FinalStatus(JobStatus.PARTIAL, StopReason.BLOCKED)
    if counts.cell_count(CellStatus.FAILED):
        return FinalStatus(JobStatus.PARTIAL, StopReason.ERROR_BUDGET)
    if counts.cell_count(CellStatus.PENDING) or counts.cell_count(CellStatus.RUNNING):
        return FinalStatus(JobStatus.FAILED, error=UNFINISHED_ERROR)
    if counts.cell_count(CellStatus.SKIPPED):
        # A resumed run of a PARTIAL(MAX_RESULTS) job: the budget was already used up.
        return FinalStatus(JobStatus.PARTIAL, StopReason.MAX_RESULTS)
    return FinalStatus(JobStatus.COMPLETED)


def redact(text: str) -> str:
    """Remove URL user info and ``key=value`` secrets from ``text``."""
    return _SECRET_WORDS.sub(r"\1=***", _USERINFO.sub("://***@", text))


def error_text(exc: BaseException) -> str:
    """The ``Job.error`` of a failed run: a code and a redacted message of at most 300 chars."""
    if isinstance(exc, LocationNotFound):
        prefix = "location_not_found"
    elif isinstance(exc, GeocoderUnavailable):
        prefix = "geocoder_unavailable"
    else:
        prefix = type(exc).__name__
    text = f"{prefix}: {redact(str(exc))}" if str(exc) else prefix
    return text[:ERROR_MAX_CHARS]


def unwrap(exc: BaseException) -> BaseException:
    """The single exception inside (nested) one-member exception groups."""
    while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        exc = exc.exceptions[0]
    return exc
