"""E15-E17: the ``run_export`` handler, atomic files and idempotency; CLI file writes."""

import errno
import hashlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from leadatlas.domain import (
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportStatus,
    InvalidInput,
    LeadFilter,
    LeadView,
    StorageError,
)
from leadatlas.export import (
    COLUMNS,
    ColumnDef,
    ExportService,
    ExportServiceDeps,
    LeadExporter,
    download_filename,
    slugify,
    write_export_to_path,
)
from leadatlas.export.service import classify_error, parse_payload
from tests.fakes import FakeClock, FakeMaintenanceRepo, InMemoryExportRepo
from tests.unit.export.fixture_leads import fixture_leads
from tests.unit.export.service_fakes import TASK


class StreamRepo:
    """Only ``stream`` is used by the export task; it yields preset leads."""

    def __init__(self, leads: list[LeadView], *, fail_after: int | None = None) -> None:
        self.leads = leads
        self.fail_after = fail_after
        self.filters: list[LeadFilter] = []

    async def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        self.filters.append(flt)
        for i, lead in enumerate(self.leads):
            if self.fail_after is not None and i == self.fail_after:
                msg = "connection lost"
                raise StorageError(msg)
            yield lead


class LiveTasks:
    def __init__(self, live: set[str] | None = None) -> None:
        self.live = live or set()

    async def has_live(self, dedup_key: str) -> bool:
        return dedup_key in self.live


def _names(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def _boom(_: LeadView) -> str:
    msg = "getter bug"
    raise RuntimeError(msg)


BROKEN = (*COLUMNS[:3], ColumnDef("boom", "Boom", _boom, COLUMNS[0].type, COLUMNS[0].profiles))


def _service(
    tmp_path: Path, leads: StreamRepo, *, columns: tuple[ColumnDef, ...] = COLUMNS
) -> tuple[ExportService, InMemoryExportRepo, FakeClock]:
    clock = FakeClock()
    exports = InMemoryExportRepo(clock)
    deps = ExportServiceDeps(
        exports=exports,
        businesses=leads,  # type: ignore[arg-type]  # only stream() is needed
        maintenance=FakeMaintenanceRepo(),
        live_tasks=LiveTasks(),
        task=TASK,
        exporter=LeadExporter(columns=columns, batch_rows=2, csv_excel_text=True),
        clock=clock,
        export_dir=tmp_path / "exports",
        ttl_s=3600,
    )
    return ExportService(deps), exports, clock


async def _create(exports: InMemoryExportRepo, fmt: ExportFormat = ExportFormat.CSV) -> ExportId:
    record = await exports.create(LeadFilter(), fmt, ExportProfile.FULL, None)
    return record.id


async def test_happy_path_marks_ready_with_matching_checksum(tmp_path: Path) -> None:
    """E16."""
    service, exports, clock = _service(tmp_path, StreamRepo(fixture_leads()))
    export_id = await _create(exports, ExportFormat.XLSX)
    await service.handle({"export_id": str(export_id)}, attempt=1)
    record = exports.exports[export_id]
    assert record.status is ExportStatus.READY
    assert record.path == f"{export_id}.{record.sha256}.xlsx"
    final = tmp_path / "exports" / record.path
    data = final.read_bytes()
    assert record.row_count == 6
    assert record.size_bytes == len(data)
    assert record.sha256 == hashlib.sha256(data).hexdigest()
    assert record.expires_at is not None
    assert (record.expires_at - clock.now()).total_seconds() == 3600
    assert sorted(p.name for p in final.parent.iterdir()) == [final.name]


async def test_redelivery_after_success_is_a_noop(tmp_path: Path) -> None:
    """E17, first half: the second run changes nothing."""
    repo = StreamRepo(fixture_leads())
    service, exports, _ = _service(tmp_path, repo)
    export_id = await _create(exports)
    await service.run_export(export_id, final_attempt=False)
    first = exports.exports[export_id]
    await service.run_export(export_id, final_attempt=False)
    assert exports.exports[export_id] == first
    assert len(repo.filters) == 1


async def test_retry_after_a_crash_writes_one_correct_file(tmp_path: Path) -> None:
    """E17, second half: a crash left a part file and a RUNNING row; the retry writes one file.

    The retry uses its own part file; the dead attempt's one is left to ``cleanup_files``.
    """
    service, exports, _ = _service(tmp_path, StreamRepo(fixture_leads()))
    export_id = await _create(exports)
    await exports.set_running(export_id)
    directory = tmp_path / "exports"
    directory.mkdir()
    (directory / f"{export_id}.csv.part").write_bytes(b"half a file")
    await service.run_export(export_id, final_attempt=False)
    record = exports.exports[export_id]
    assert record.status is ExportStatus.READY
    assert record.path is not None
    assert _names(directory) == sorted([record.path, f"{export_id}.csv.part"])
    assert (directory / f"{export_id}.csv.part").read_bytes() == b"half a file"
    assert (directory / record.path).read_bytes().startswith(b"\xef\xbb\xbf")


async def test_getter_failure_fails_the_export_and_leaves_no_file(tmp_path: Path) -> None:
    """E15: a getter bug is not retryable: FAILED at once, no final file, no part file."""
    service, exports, _ = _service(tmp_path, StreamRepo(fixture_leads()), columns=BROKEN)
    export_id = await _create(exports)
    with pytest.raises(RuntimeError, match="getter bug"):
        await service.run_export(export_id, final_attempt=False)
    record = exports.exports[export_id]
    assert record.status is ExportStatus.FAILED
    assert record.error == "export: RuntimeError"
    assert list((tmp_path / "exports").iterdir()) == []


async def test_storage_error_is_retried_until_the_last_attempt(tmp_path: Path) -> None:
    service, exports, _ = _service(tmp_path, StreamRepo(fixture_leads(), fail_after=3))
    export_id = await _create(exports)
    with pytest.raises(StorageError):
        await service.handle({"export_id": str(export_id)}, attempt=1)
    assert exports.exports[export_id].status is ExportStatus.RUNNING
    assert list((tmp_path / "exports").iterdir()) == []
    with pytest.raises(StorageError):
        await service.handle({"export_id": str(export_id)}, attempt=3)
    record = exports.exports[export_id]
    assert record.status is ExportStatus.FAILED
    assert record.error == "storage: StorageError"


async def test_missing_failed_or_expired_records_are_skipped(tmp_path: Path) -> None:
    repo = StreamRepo(fixture_leads())
    service, exports, _ = _service(tmp_path, repo)
    await service.run_export(ExportId(uuid.uuid4()), final_attempt=True)
    failed = await _create(exports)
    await exports.set_failed(failed, "earlier")
    await service.run_export(failed, final_attempt=True)
    assert exports.exports[failed].error == "earlier"
    assert repo.filters == []


@pytest.mark.parametrize(
    "payload",
    [{}, {"export_id": 5}, {"export_id": "not-a-uuid"}, {"export_id": str(uuid.uuid4()), "x": 1}],
)
def test_invalid_payloads(payload: dict[str, object]) -> None:
    with pytest.raises(InvalidInput):
        parse_payload(payload)  # type: ignore[arg-type]


def test_classify_error() -> None:
    assert classify_error(StorageError("x")) == ("storage: StorageError", True)
    assert classify_error(OSError(errno.ENOSPC, "full")) == ("disk: no space", False)
    assert classify_error(OSError(errno.EIO, "io")) == ("disk: EIO", True)
    assert classify_error(OSError("no errno")) == ("disk: OSError", True)
    assert classify_error(KeyError("k")) == ("export: KeyError", False)


async def test_write_export_to_path_is_atomic(tmp_path: Path) -> None:
    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    target = tmp_path / "leads.ndjson"

    async def leads() -> AsyncIterator[LeadView]:
        for lead in fixture_leads():
            yield lead

    result = await write_export_to_path(
        exporter, target, leads(), ExportFormat.JSON, ExportProfile.COMPACT, overwrite=False
    )
    data = target.read_bytes()
    assert result.rows == 6
    assert result.size_bytes == len(data)
    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert _names(tmp_path) == ["leads.ndjson"]


async def test_crash_mid_export_leaves_no_half_file_and_keeps_the_old_one(tmp_path: Path) -> None:
    target = tmp_path / "leads.csv"
    target.write_bytes(b"previous export")
    exporter = LeadExporter(columns=BROKEN, batch_rows=1, csv_excel_text=True)

    async def leads() -> AsyncIterator[LeadView]:
        for lead in fixture_leads():
            yield lead

    with pytest.raises(RuntimeError):
        await write_export_to_path(
            exporter, target, leads(), ExportFormat.CSV, ExportProfile.FULL, overwrite=True
        )
    assert target.read_bytes() == b"previous export"
    assert _names(tmp_path) == ["leads.csv"]


def test_names() -> None:
    assert slugify("Dentists — Dhaka, BD!") == "dentists-dhaka-bd"
    assert slugify(None) == "leads"
    assert slugify("ঢাকা") == "leads"
    assert slugify("a" * 39 + "-b" + "c" * 10) == "a" * 39
    stamp = datetime(2026, 11, 27, 10, 15, tzinfo=UTC)
    assert download_filename("Cafe Search", stamp, ExportProfile.FULL, "xlsx") == (
        "leadatlas-cafe-search-20261127-1015-full.xlsx"
    )
