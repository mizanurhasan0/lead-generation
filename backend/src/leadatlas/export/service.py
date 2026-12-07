"""The ``run_export`` task handler and export-file cleanup (07 §6.2, §6.3).

Delivery is at least once, so ``run_export`` is idempotent: it acts on the stored record's
current status and returns without effect once the export is ``READY``, ``FAILED`` or
``EXPIRED``. The status writes are conditional (a ``ready`` record is final), so of two
deliveries racing on one export only the first changes its record. A final file is named after
its content, so the recorded checksum matches the recorded file however deliveries interleave.
A file nobody recorded is left to cleanup. Error texts stored on a record are short class-level
texts, never row content.
"""

import asyncio
import errno
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

import structlog

from leadatlas.domain import (
    BusinessRepo,
    Clock,
    Exporter,
    ExportFile,
    ExportId,
    ExportRepo,
    ExportStatus,
    InvalidInput,
    JsonValue,
    MaintenanceRepo,
    StorageError,
)
from leadatlas.export.files import EXTENSIONS, stored_name, write_export_file
from leadatlas.export.housekeeping import ExportHousekeeping, LiveTaskProbe

MAX_ATTEMPTS: Final = 3
"""06 A7.3: ``run_export`` is tried at most three times."""
_OPEN: Final = frozenset({ExportStatus.PENDING, ExportStatus.RUNNING})

_log = structlog.get_logger(__name__)


def parse_payload(payload: Mapping[str, JsonValue]) -> ExportId:
    """The export id of a ``{"export_id": "<uuid>"}`` payload; anything else is ``InvalidInput``."""
    raw = payload.get("export_id")
    if not isinstance(raw, str) or set(payload) != {"export_id"}:
        msg = 'run_export payload must be {"export_id": "<uuid>"}'
        raise InvalidInput(msg)
    try:
        return ExportId(uuid.UUID(raw))
    except ValueError as exc:
        msg = "run_export payload has an invalid export_id"
        raise InvalidInput(msg) from exc


def classify_error(exc: BaseException) -> tuple[str, bool]:
    """A short error text and whether a retry could succeed.

    Storage errors and transient disk errors are retried; a full disk and every other
    exception (a getter bug) are not.
    """
    if isinstance(exc, StorageError):
        return f"storage: {type(exc).__name__}", True
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "disk: no space", False
        code = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
        return f"disk: {code}", True
    return f"export: {type(exc).__name__}", False


@dataclass(frozen=True, slots=True)
class ExportServiceDeps:
    """Collaborators of ``ExportService``; built once by the composition root.

    ``task`` is the name of the queue task that runs stored exports. This package declares no
    task name: ``jobs`` does (``TASK_RUN_EXPORT`` there), and the dedup keys asked of the
    live-task probe are built from the name handed over here.
    """

    exports: ExportRepo
    businesses: BusinessRepo
    maintenance: MaintenanceRepo
    live_tasks: LiveTaskProbe
    task: str
    exporter: Exporter
    clock: Clock
    export_dir: Path
    ttl_s: int


class ExportService:
    """Runs stored exports and cleans the export directory."""

    def __init__(self, deps: ExportServiceDeps) -> None:
        self._d = deps
        self._housekeeping = ExportHousekeeping(
            exports=deps.exports,
            maintenance=deps.maintenance,
            live_tasks=deps.live_tasks,
            task=deps.task,
            export_dir=deps.export_dir,
        )

    async def handle(self, payload: Mapping[str, JsonValue], *, attempt: int) -> None:
        """Task handler body: validate the payload and run the export (``attempt`` is 1-based)."""
        await self.run_export(parse_payload(payload), final_attempt=attempt >= MAX_ATTEMPTS)

    async def run_export(self, export_id: ExportId, *, final_attempt: bool) -> None:
        """Produce the file of one stored export (07 §6.2 steps 1-6); idempotent."""
        d = self._d
        record = await d.exports.get(export_id)
        if record is None:
            _log.warning("export.missing", export_id=str(export_id))
            return
        if record.status not in _OPEN:
            _log.info("export.duplicate_delivery", export_id=str(export_id), status=record.status)
            return
        if not await self._start(export_id):
            _log.info("export.finished_meanwhile", export_id=str(export_id))
            return
        try:
            await asyncio.to_thread(d.export_dir.mkdir, parents=True, exist_ok=True)
            await self._publish(export_id, record)
        except Exception as exc:
            if await self._record_failure(export_id, exc, final_attempt=final_attempt):
                raise

    async def _start(self, export_id: ExportId) -> bool:
        """Mark the export ``RUNNING``; whether this delivery still has work to do.

        Another delivery may have finished the export between the read and this write. A
        ``ready`` or ``expired`` export is final and needs nothing; a ``failed`` one can still
        be completed by this delivery's file, so the attempt goes on without the mark.
        """
        if await self._d.exports.set_running(export_id):
            return True
        current = await self._d.exports.get(export_id)
        return current is not None and current.status is ExportStatus.FAILED

    async def _publish(self, export_id: ExportId, record: ExportFile) -> None:
        """Write this delivery's file, publish it under its own checksum and record it."""
        d = self._d
        written = await write_export_file(
            d.exporter,
            d.export_dir / f"{record.id}.{EXTENSIONS[record.fmt]}",  # names the temporary file
            d.businesses.stream(record.filter),
            record.fmt,
            record.profile,
            # The final name carries the checksum: a file already there holds these very bytes.
            overwrite=True,
            final_for=lambda sha256: d.export_dir / stored_name(record, sha256),
        )
        name = stored_name(record, written.sha256)
        if not await d.exports.set_ready(
            export_id,
            row_count=written.rows,
            size_bytes=written.size_bytes,
            sha256=written.sha256,
            path=name,
            expires_at=d.clock.now() + timedelta(seconds=d.ttl_s),
        ):
            await self._discard_refused(export_id, name)
            return
        _log.info("export.ready", export_id=str(export_id), rows=written.rows)

    async def _discard_refused(self, export_id: ExportId, name: str) -> None:
        """Another delivery was recorded first, or the export expired meanwhile.

        When the record is ``ready`` with another file, this delivery's file is removed at once;
        a ``ready`` record never changes. Anything else is left to ``cleanup_files``.
        """
        _log.info("export.recorded_by_other_delivery", export_id=str(export_id))
        current = await self._d.exports.get(export_id)
        if current is not None and current.status is ExportStatus.READY and current.path != name:
            await asyncio.to_thread((self._d.export_dir / name).unlink, missing_ok=True)

    async def _record_failure(
        self, export_id: ExportId, exc: Exception, *, final_attempt: bool
    ) -> bool:
        """Handle a failed attempt; whether its error must be re-raised for the queue to retry.

        On the last attempt, or for an error that cannot succeed on retry (a getter bug, disk
        full), the export is set ``failed`` first; ``error`` is a short class-level text, never
        row content. That write is conditional, so another delivery of the same export that
        finished it meanwhile is untouched: when the failure is refused, the export is ready,
        expired, or already failed with an earlier error, and this delivery ends quietly.
        """
        error, retryable = classify_error(exc)
        _log.warning("export.failed", export_id=str(export_id), error=error)
        if not (final_attempt or not retryable):
            return True  # the queue retries; a retry after another delivery finished it is a no-op
        if await self._d.exports.set_failed(export_id, error):
            return True
        _log.info("export.not_failed_by_this_delivery", export_id=str(export_id))
        return False

    async def cleanup_files(self, now: datetime) -> int:
        """Remove expired, orphaned and stale export files (07 §6.3); returns files deleted."""
        return await self._housekeeping.run(now)
