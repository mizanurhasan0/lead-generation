"""Fakes for the export task tests: lead streams that interleave, fail or diverge on demand."""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Never

from leadatlas.domain import (
    ExportFile,
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportStatus,
    LeadFilter,
    LeadView,
)
from leadatlas.export import ExportService, ExportServiceDeps, LeadExporter
from tests.fakes import FakeClock, FakeMaintenanceRepo, InMemoryExportRepo
from tests.unit.export.fixture_leads import fixture_leads

FULL = ExportProfile.FULL


class NoTasks:
    """No live queue task: every ``RUNNING`` export older than six hours counts as stale."""

    async def has_live(self, dedup_key: str) -> bool:
        del dedup_key
        return False


class SlowRepo:
    """Streams the fixture leads, yielding to the loop between rows so two runs interleave.

    ``repeat`` scales how many leads a delivery sees, for data that changed between deliveries.
    """

    def __init__(self) -> None:
        self.deliveries = 0
        self.repeat = 1

    async def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        del flt
        self.deliveries += 1
        for lead in fixture_leads() * (50 * self.repeat):
            await asyncio.sleep(0)
            yield lead


class DivergingRepo(SlowRepo):
    """Every delivery sees more leads than the one before (the data changed in between)."""

    async def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        self.repeat = self.deliveries + 1
        async for lead in super().stream(flt):
            yield lead


class SignallingExports(InMemoryExportRepo):
    """Export records that signal when one of them is recorded ``READY``."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.ready = asyncio.Event()

    async def set_ready(  # noqa: PLR0913 - mirrors the port signature
        self,
        export_id: ExportId,
        *,
        row_count: int,
        size_bytes: int,
        sha256: str,
        path: str,
        expires_at: datetime,
    ) -> bool:
        recorded = await super().set_ready(
            export_id,
            row_count=row_count,
            size_bytes=size_bytes,
            sha256=sha256,
            path=path,
            expires_at=expires_at,
        )
        if recorded:
            self.ready.set()
        return recorded


class SecondDeliveryFails:
    """Streams for every delivery; the second one fails once the export is ready."""

    def __init__(self, exports: SignallingExports) -> None:
        self._exports = exports
        self.deliveries = 0

    async def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        del flt
        self.deliveries += 1
        failing = self.deliveries == 2
        for lead in fixture_leads():
            yield lead
            await asyncio.sleep(0)
        if failing:
            await self._exports.ready.wait()
            raise RuntimeError("this attempt lost its data source")


class DeadSource:
    """The lead stream of every delivery raises at once, before the first row."""

    def __init__(self) -> None:
        self.deliveries = 0

    def stream(self, flt: LeadFilter) -> Never:
        del flt
        self.deliveries += 1
        raise RuntimeError("this attempt lost its data source")


class LaggingReads(InMemoryExportRepo):
    """``get`` answers a frozen earlier record of chosen exports; the writes land on the store.

    That is a delivery that read the record just before another delivery finished the export.
    """

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.earlier: dict[ExportId, ExportFile] = {}

    async def get(self, export_id: ExportId) -> ExportFile | None:
        return self.earlier.get(export_id) or await super().get(export_id)


class RacingExports(SignallingExports, LaggingReads):
    """Records that signal when ready, and that a lagging delivery keeps reading as ``RUNNING``."""


async def stored(exports: InMemoryExportRepo, export_id: ExportId) -> ExportFile:
    """The record as it is in the store, whatever a lagging ``get`` would answer."""
    record = await InMemoryExportRepo.get(exports, export_id)
    assert record is not None
    return record


def crash_before_recording(exports: InMemoryExportRepo, export_id: ExportId) -> None:
    """Put the row back as a crash between publishing and ``set_ready`` left it: still
    ``RUNNING``, with no file data.

    No repository write can produce that any more (a ``ready`` export is final), so the store
    is changed directly.
    """
    record = exports.exports[export_id]
    exports.exports[export_id] = ExportFile.model_validate(
        {
            **record.model_dump(),
            "status": ExportStatus.RUNNING,
            "row_count": None,
            "size_bytes": None,
            "sha256": None,
            "path": None,
            "expires_at": None,
            "finished_at": None,
        }
    )


class HeldFirstRecord(InMemoryExportRepo):
    """While ``hold`` is on, the first ``set_ready`` waits until a second delivery is about to
    record too and then goes first: a publisher that stalled before recording."""

    def __init__(self, clock: FakeClock) -> None:
        super().__init__(clock)
        self.hold = True
        self._second_arrived = asyncio.Event()
        self._first_done = asyncio.Event()
        self._arrivals = 0

    async def set_ready(  # noqa: PLR0913 - mirrors the port signature
        self,
        export_id: ExportId,
        *,
        row_count: int,
        size_bytes: int,
        sha256: str,
        path: str,
        expires_at: datetime,
    ) -> bool:
        arrival = 0
        if self.hold:
            self._arrivals += 1
            arrival = self._arrivals
        if arrival == 1:
            await asyncio.wait_for(self._second_arrived.wait(), timeout=30)
        elif arrival == 2:
            self._second_arrived.set()
            await asyncio.wait_for(self._first_done.wait(), timeout=30)
        recorded = await super().set_ready(
            export_id,
            row_count=row_count,
            size_bytes=size_bytes,
            sha256=sha256,
            path=path,
            expires_at=expires_at,
        )
        if arrival == 1:
            self._first_done.set()
        return recorded


def names(directory: Path) -> list[str]:
    """Every entry of ``directory``, sorted (hidden temporary files included)."""
    return sorted(p.name for p in directory.iterdir())


async def new_export(exports: InMemoryExportRepo, fmt: ExportFormat = ExportFormat.CSV) -> ExportId:
    """A new ``PENDING`` export of every lead in ``fmt``."""
    record = await exports.create(LeadFilter(), fmt, FULL, None)
    return record.id


TASK = "run_export"
"""The queue task of stored exports as far as these tests are concerned (the real name is
``jobs.TASK_RUN_EXPORT``, which ``export`` must not declare)."""


def new_service(
    directory: Path,
    repo: object,
    exports: InMemoryExportRepo | None = None,
    *,
    clock: FakeClock | None = None,
) -> tuple[ExportService, InMemoryExportRepo]:
    """An ``ExportService`` writing into ``directory``; ``repo`` only needs ``stream()``."""
    clock = clock or FakeClock()
    exports = exports or InMemoryExportRepo(clock)
    service = ExportService(
        ExportServiceDeps(
            exports=exports,
            businesses=repo,  # type: ignore[arg-type]  # only stream() is needed
            maintenance=FakeMaintenanceRepo(),
            live_tasks=NoTasks(),
            task=TASK,
            exporter=LeadExporter(batch_rows=7, csv_excel_text=True),
            clock=clock,
            export_dir=directory,
            ttl_s=60,
        )
    )
    return service, exports
