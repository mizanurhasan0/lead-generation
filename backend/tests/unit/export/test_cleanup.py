"""E18: cleanup of swept, orphaned, stale and old part files (07 §6.3)."""

import os
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

from leadatlas.domain import (
    ExportFile,
    ExportFormat,
    ExportProfile,
    ExportStatus,
    LeadFilter,
    SweepResult,
)
from leadatlas.export import (
    ExportService,
    ExportServiceDeps,
    LeadExporter,
    dedup_key,
    stored_name,
)
from tests.fakes import FakeClock, FakeMaintenanceRepo, InMemoryExportRepo
from tests.unit.export.service_fakes import TASK


class LiveTasks:
    def __init__(self, live: set[str]) -> None:
        self.live = live
        self.asked: list[str] = []

    async def has_live(self, dedup_key: str) -> bool:
        self.asked.append(dedup_key)
        return dedup_key in self.live


class NoLeads:
    async def stream(self, flt: LeadFilter) -> object:  # pragma: no cover - never called here
        raise AssertionError(flt)


def _touch(path: Path, mtime: float) -> Path:
    path.write_bytes(b"x")
    os.utime(path, (mtime, mtime))
    return path


async def test_cleanup_deletes_exactly_the_right_files(tmp_path: Path) -> None:
    clock = FakeClock()
    exports = InMemoryExportRepo(clock)
    directory = tmp_path / "exports"
    directory.mkdir()
    flt = LeadFilter()

    ready = await exports.create(flt, ExportFormat.CSV, ExportProfile.FULL, None)
    await exports.set_ready(
        ready.id, row_count=1, size_bytes=1, sha256="0" * 64, path=stored_name(ready, "0" * 64),
        expires_at=clock.now() + timedelta(days=7),
    )  # fmt: skip
    stale = await exports.create(flt, ExportFormat.XLSX, ExportProfile.FULL, None)
    await exports.set_running(stale.id)
    live = await exports.create(flt, ExportFormat.JSON, ExportProfile.FULL, None)
    await exports.set_running(live.id)
    clock.advance(7 * 3600)
    fresh = await exports.create(flt, ExportFormat.CSV, ExportProfile.COMPACT, None)

    now, hour = clock.now().timestamp(), 3600
    swept_name = f"{uuid.uuid4()}.csv"
    doomed = {
        # An expired row's file goes at once, whatever its age.
        "swept": _touch(directory / swept_name, now),
        # Unreferenced and older than the grace period.
        "orphan": _touch(directory / f"{uuid.uuid4()}.ndjson", now - 2 * hour),
        # A file of a ready export that is not the recorded one (a lost race).
        "unrecorded": _touch(directory / stored_name(ready, "1" * 64), now - 2 * hour),
        # Temporary files of dead attempts (per-attempt names, and the shared name of older code).
        "attempt_part": _touch(directory / f"{uuid.uuid4()}.csv.k3x_9q2a.part", now - 2 * hour),
        "ancient_part": _touch(directory / f"{uuid.uuid4()}.csv.part", now - 2 * hour),
        # The throwaway file of a umask probe (two tokens) left by a crashed attempt.
        "probe_part": _touch(
            directory / f"{uuid.uuid4()}.csv.k3x_9q2a.p7q8r9s0.part", now - 2 * hour
        ),
        # A running export's temporary file that has not been written to for over an hour.
        "live_attempt_part": _touch(directory / f"{live.id}.ndjson.a1b2c3d4.part", now - 2 * hour),
        # A stale export: its part files at once, its final file once the grace period is over.
        "stale_part": _touch(directory / f"{stale.id}.xlsx.part", now),
        "stale_final_old": _touch(directory / f"{stale.id}.csv", now - 2 * hour),
    }
    kept = {
        # Referenced by a READY row.
        "ready": _touch(directory / stored_name(ready, "0" * 64), now - 2 * hour),
        # Finding 2: published after the rows were read, so no row references it yet. Nothing
        # younger than the grace period is deleted, whatever the rows say.
        "just_published": _touch(directory / f"{uuid.uuid4()}.xlsx", now - 5),
        "stale_final_fresh": _touch(directory / stored_name(stale, "0" * 64), now - 5),
        # Belongs to an export that is still PENDING (it may be renaming right now).
        "renamed_active": _touch(directory / stored_name(fresh, "0" * 64), now - 2 * hour),
        # Temporary files written to within the hour.
        "live_part": _touch(directory / f"{live.id}.ndjson.part", now),
        "fresh_part": _touch(directory / f"{fresh.id}.csv.part", now - 60),
        # Not a name this module produces.
        "old_part": _touch(directory / f"{fresh.id}.csv.part.old", now - 2 * hour),
        "unrelated": _touch(directory / "notes.txt", now - 10**6),
    }
    maintenance = FakeMaintenanceRepo(
        SweepResult(expired_export_paths=(swept_name, "../escape.csv", "sub/x.csv"))
    )
    probe = LiveTasks({dedup_key(TASK, live.id)})
    service = ExportService(
        ExportServiceDeps(
            exports=exports,
            businesses=NoLeads(),  # type: ignore[arg-type]  # not used by cleanup
            maintenance=maintenance,
            live_tasks=probe,
            task=TASK,
            exporter=LeadExporter(batch_rows=1, csv_excel_text=True),
            clock=clock,
            export_dir=directory,
            ttl_s=60,
        )
    )
    removed = await service.cleanup_files(clock.now())

    assert {name for name, path in doomed.items() if path.exists()} == set()
    assert {name for name, path in kept.items() if not path.exists()} == set()
    assert removed == len(doomed)
    assert maintenance.sweeps == [clock.now()]
    assert exports.exports[stale.id].status is ExportStatus.FAILED
    assert exports.exports[stale.id].error == "stale"
    assert exports.exports[live.id].status is ExportStatus.RUNNING
    assert set(probe.asked) == {dedup_key(TASK, stale.id), dedup_key(TASK, live.id)}


async def test_cleanup_of_a_missing_directory_is_a_noop(tmp_path: Path) -> None:
    clock = FakeClock()
    service = ExportService(
        ExportServiceDeps(
            exports=InMemoryExportRepo(clock),
            businesses=NoLeads(),  # type: ignore[arg-type]  # not used by cleanup
            maintenance=FakeMaintenanceRepo(),
            live_tasks=LiveTasks(set()),
            task=TASK,
            exporter=LeadExporter(batch_rows=1, csv_excel_text=True),
            clock=clock,
            export_dir=tmp_path / "missing",
            ttl_s=60,
        )
    )
    assert await service.cleanup_files(clock.now()) == 0


class FinishingDuringCleanup(InMemoryExportRepo):
    """A late attempt records an export right after cleanup listed it as stale."""

    def __init__(self, clock: FakeClock, *, expires_at: datetime) -> None:
        super().__init__(clock)
        self._expires_at = expires_at
        self._listed = False

    async def list_stale_running(self, before: datetime) -> Sequence[ExportFile]:
        listed = await super().list_stale_running(before)
        if not self._listed:
            self._listed = True
            for record in listed:
                await self.set_ready(
                    record.id,
                    row_count=1,
                    size_bytes=1,
                    sha256="0" * 64,
                    path=stored_name(record, "0" * 64),
                    expires_at=self._expires_at,
                )
        return listed


async def test_an_export_finishing_during_cleanup_is_not_failed(tmp_path: Path) -> None:
    """Review F2: a late attempt records the export between cleanup listing it as stale and
    failing it. The failure is refused, so cleanup neither fails the export nor deletes its
    file: only what it did fail counts as stale."""
    clock = FakeClock()
    exports = FinishingDuringCleanup(clock, expires_at=clock.now() + timedelta(days=7))
    directory = tmp_path / "exports"
    directory.mkdir()
    late = await exports.create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, None)
    await exports.set_running(late.id)
    clock.advance(7 * 3600)
    # Older than the grace period: only the stale rule could have deleted it.
    final = _touch(directory / stored_name(late, "0" * 64), clock.now().timestamp() - 7200)
    service = ExportService(
        ExportServiceDeps(
            exports=exports,
            businesses=NoLeads(),  # type: ignore[arg-type]  # not used by cleanup
            maintenance=FakeMaintenanceRepo(),
            live_tasks=LiveTasks(set()),
            task=TASK,
            exporter=LeadExporter(batch_rows=1, csv_excel_text=True),
            clock=clock,
            export_dir=directory,
            ttl_s=60,
        )
    )

    assert await service.cleanup_files(clock.now()) == 0

    assert final.exists()
    done = exports.exports[late.id]
    assert (done.status, done.error) == (ExportStatus.READY, None)
