"""Builders for ``JobSignal`` payloads (06 A8) and a safe publish helper.

Signals are wake-ups: the job row stays the source of truth, so a lost or failed publish can
only delay an update. ``PgJobSignals`` (the PostgreSQL transport) lives in ``signals_pg.py``.
"""

from collections.abc import Mapping

import structlog

from leadatlas.domain import (
    BlockKind,
    Cell,
    CellStatus,
    JobId,
    JobSignal,
    JobSignals,
    JobSignalType,
    JobStatus,
    JsonValue,
    Progress,
    StopReason,
)

_log = structlog.get_logger(__name__)


def progress_signal(job_id: JobId, status: JobStatus, progress: Progress) -> JobSignal:
    """``progress``: the stage and write time; subscribers re-read the job row."""
    data: Mapping[str, JsonValue] = {
        "status": status.value,
        "stage": progress.stage.value,
        "updated_at": progress.updated_at.isoformat(),
    }
    return JobSignal(job_id=job_id, type=JobSignalType.PROGRESS, data=data)


def cell_signal(  # noqa: PLR0913 - the fields of the SSE ``cell`` event (06 A8)
    job_id: JobId,
    keyword: str,
    cell: Cell,
    status: CellStatus,
    *,
    found: int,
    new: int,
    saturated_unsplit: bool = False,
) -> JobSignal:
    """``cell``: sent after each ``finish_cell``."""
    data: Mapping[str, JsonValue] = {
        "cell_id": str(cell.id),
        "keyword": keyword,
        "status": status.value,
        "found": found,
        "new": new,
        "depth": cell.depth,
        "saturated_unsplit": saturated_unsplit,
    }
    return JobSignal(job_id=job_id, type=JobSignalType.CELL, data=data)


def block_signal(
    job_id: JobId,
    target: str,
    kind: BlockKind | None,
    *,
    retry_after_s: float | None,
    waiting: bool,
) -> JobSignal:
    """``block``: on a block signal, and when a breaker wait starts or is refused."""
    data: Mapping[str, JsonValue] = {
        "target": target,
        "kind": None if kind is None else kind.value,
        "retry_after_s": retry_after_s,
        "waiting": waiting,
    }
    return JobSignal(job_id=job_id, type=JobSignalType.BLOCK, data=data)


def status_signal(
    job_id: JobId, status: JobStatus, stop_reason: StopReason | None, error: str | None
) -> JobSignal:
    """``status``: after every status change."""
    data: Mapping[str, JsonValue] = {
        "status": status.value,
        "stop_reason": None if stop_reason is None else stop_reason.value,
        "error": error,
    }
    return JobSignal(job_id=job_id, type=JobSignalType.STATUS, data=data)


async def publish_safely(signals: JobSignals, signal: JobSignal) -> None:
    """Publish ``signal``; a failure is logged at warning and otherwise ignored (06 A4.9)."""
    try:
        await signals.publish(signal)
    except Exception:  # boundary: a lost wake-up only delays an update (06 D4)
        _log.warning("signal.publish_failed", type=signal.type, exc_info=True)
