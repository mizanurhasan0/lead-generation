"""Export directory cleanup (07 §6.3), called from the worker's maintenance loop.

Only files whose names this module could have produced (``<uuid>.<sha256>.<ext>``,
``<uuid>.<ext>`` of older code, ``<uuid>.<ext>.part`` and the per-attempt
``<uuid>.<ext>.<token>.part``) are ever deleted, so a misconfigured
``export_dir`` cannot lose unrelated files. A final file is never deleted while it is younger
than the grace period: the rows are read before the directory is scanned, so a file that an
export has just published looks unreferenced for a moment."""

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, Protocol

import structlog

from leadatlas.domain import ExportRepo, ExportStatus, MaintenanceRepo, PageRequest
from leadatlas.export.files import dedup_key

PART_MAX_AGE_S: Final = 3_600
"""Grace period of one hour. A ``.part`` file older than this belongs to no running export
(07 §6.3 step 2), and a final file is deleted only once it is this old, whatever its row says."""
STALE_RUNNING_S: Final = 6 * 3_600
"""A ``running`` row older than six hours with no live task is stale (07 §6.3 step 3)."""
STALE_ERROR: Final = "stale"
_PAGE_LIMIT: Final = 200
_ACTIVE: Final = frozenset({ExportStatus.PENDING, ExportStatus.RUNNING})
# Final files: ``<uuid>.<sha256>.<ext>`` (``files.stored_name``) or ``<uuid>.<ext>`` (older code).
# Temporary files: ``<uuid>.<ext>.part`` (older code) or ``<uuid>.<ext>.<token>[.<token>].part``
# (one token per attempt, a second one for the throwaway file of ``files.created_file_mode``).
_NAME = re.compile(
    r"(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"(?:\.[0-9a-f]{64})?"
    r"\.(?:csv|xlsx|ndjson)(?P<part>(?:\.[A-Za-z0-9_]{1,32}){0,2}\.part)?"
)

_log = structlog.get_logger(__name__)


class LiveTaskProbe(Protocol):
    """Whether a queue task with this dedup key is waiting or running under a valid lease.

    Structurally satisfied by the jobs ``QueueBackend.has_live`` (06 A7.2).
    """

    async def has_live(self, dedup_key: str) -> bool:
        """``True`` when the task is ready, or running with a valid lease."""
        ...


@dataclass(frozen=True, slots=True)
class _Entry:
    path: Path
    export_id: uuid.UUID
    is_part: bool
    mtime: float


@dataclass(frozen=True, slots=True)
class _References:
    names: frozenset[str]  # stored paths of READY rows
    active: frozenset[uuid.UUID]  # PENDING or RUNNING rows, which may be mid-rename


def _scan(directory: Path) -> list[_Entry]:
    if not directory.is_dir():
        return []
    entries = []
    for path in directory.iterdir():
        match = _NAME.fullmatch(path.name)
        if match is None or not path.is_file():
            continue
        entries.append(
            _Entry(path, uuid.UUID(match["id"]), match["part"] is not None, path.stat().st_mtime)
        )
    return entries


def _delete(paths: list[Path]) -> int:
    for path in paths:
        path.unlink(missing_ok=True)
    return len(paths)


@dataclass(frozen=True, slots=True)
class ExportHousekeeping:
    """Deletes swept, orphaned and stale export files and fails stale running exports."""

    exports: ExportRepo
    maintenance: MaintenanceRepo
    live_tasks: LiveTaskProbe
    task: str  # the queue task's name; dedup keys are built from it
    export_dir: Path

    async def run(self, now: datetime) -> int:
        """One cleanup pass at time ``now``; returns the number of files deleted."""
        swept = await self.maintenance.sweep(now)
        expired = [p for p in map(self._inside, swept.expired_export_paths) if p is not None]
        removed = await asyncio.to_thread(_delete, expired)
        stale = await self._fail_stale(now)
        refs = await self._references()
        entries = await asyncio.to_thread(_scan, self.export_dir)
        cutoff = now.timestamp() - PART_MAX_AGE_S
        doomed = [e.path for e in entries if self._doomed(e, refs, stale, cutoff)]
        removed += await asyncio.to_thread(_delete, doomed)
        _log.info("export.cleanup", removed=removed, stale=len(stale))
        return removed

    @staticmethod
    def _doomed(e: _Entry, refs: _References, stale: set[uuid.UUID], cutoff: float) -> bool:
        if e.is_part:
            # Temporary files belong to attempts: a stale export's go at once, any other once
            # it has not been written to for the grace period.
            return e.export_id in stale or e.mtime < cutoff
        if e.mtime >= cutoff:
            # Grace period: a final file this young may be one an export is publishing right
            # now (its row was read before the directory scan, or a late attempt of a row that
            # was just marked stale is still recording it), whatever the rows say.
            return False
        if e.export_id in stale:
            return True
        return e.path.name not in refs.names and e.export_id not in refs.active

    def _inside(self, relative: str) -> Path | None:
        candidate = self.export_dir / relative
        if candidate.parent != self.export_dir or _NAME.fullmatch(candidate.name) is None:
            _log.warning("export.cleanup_refused", reason="path outside export_dir")
            return None
        return candidate

    async def _fail_stale(self, now: datetime) -> set[uuid.UUID]:
        before = now - timedelta(seconds=STALE_RUNNING_S)
        stale: set[uuid.UUID] = set()
        for record in await self.exports.list_stale_running(before):
            if await self.live_tasks.has_live(dedup_key(self.task, record.id)):
                continue
            # Only an export this pass did fail is stale: a late attempt may have recorded the
            # file since the row was listed, and that ready record is final.
            if await self.exports.set_failed(record.id, STALE_ERROR):
                stale.add(record.id)
        return stale

    async def _references(self) -> _References:
        names: set[str] = set()
        active: set[uuid.UUID] = set()
        cursor: str | None = None
        while True:
            page = await self.exports.list(PageRequest(limit=_PAGE_LIMIT, cursor=cursor))
            for e in page.items:
                if e.status is ExportStatus.READY and e.path is not None:
                    names.add(e.path)
                elif e.status in _ACTIVE:
                    active.add(e.id)
            if page.next_cursor is None:
                return _References(frozenset(names), frozenset(active))
            cursor = page.next_cursor
