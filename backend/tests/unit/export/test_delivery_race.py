"""Concurrent deliveries of one export, and deliveries after a crash (07 §6.2 at-least-once).

The queue can deliver ``run_export`` twice at once (a stale lease), and again after a worker
died between publishing a file and recording it. Two deliveries never share a temporary file, and
a final file is named after its content, so no delivery changes the bytes another one records.
The publish step itself is in ``test_publish.py``, temporary files in ``test_part_files.py``.
"""

import asyncio
import hashlib
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from openpyxl.packaging.core import DocumentProperties
from openpyxl.workbook import workbook as openpyxl_workbook

from leadatlas.domain import ExportFile, ExportFormat, ExportStatus
from tests.fakes import FakeClock
from tests.fakes.clock import DEFAULT_START
from tests.unit.export.service_fakes import (
    DivergingRepo,
    HeldFirstRecord,
    SecondDeliveryFails,
    SignallingExports,
    SlowRepo,
    crash_before_recording,
    names,
    new_export,
    new_service,
    stored,
)


def assert_record_matches_file(directory: Path, record: ExportFile) -> bytes:
    """The recorded checksum and size are those of the file the record points at."""
    data = (directory / str(record.path)).read_bytes()
    assert record.status is ExportStatus.READY
    assert (record.sha256, record.size_bytes) == (hashlib.sha256(data).hexdigest(), len(data))
    return data


# ------------------------------------------------------------------ two deliveries at once


async def test_concurrent_deliveries_publish_exactly_one_file(tmp_path: Path) -> None:
    """Two runs of one export never share a temporary file; one file, a matching checksum."""
    repo = SlowRepo()
    service, exports = new_service(tmp_path, repo)
    export_id = await new_export(exports)
    await asyncio.gather(
        service.run_export(export_id, final_attempt=False),
        service.run_export(export_id, final_attempt=False),
    )
    assert repo.deliveries == 2
    done = await stored(exports, export_id)
    assert done.status is ExportStatus.READY
    assert done.error is None
    assert names(tmp_path) == [done.path]
    data = (tmp_path / str(done.path)).read_bytes()
    assert done.sha256 == hashlib.sha256(data).hexdigest()
    assert done.size_bytes == len(data)
    assert data.count(b"\r\n") == 301  # one complete file, never two streams interleaved


async def test_concurrent_deliveries_of_different_data_keep_one_consistent_file(
    tmp_path: Path,
) -> None:
    """With the data changed between the two deliveries, the published file is one complete
    export, never two streams mixed, and the record describes that file. The delivery that
    lost the publish race finds the export recorded and ends quietly."""
    service, exports = new_service(tmp_path, DivergingRepo())
    export_id = await new_export(exports)
    outcomes = await asyncio.gather(
        service.run_export(export_id, final_attempt=False),
        service.run_export(export_id, final_attempt=False),
        return_exceptions=True,
    )
    assert not [o for o in outcomes if isinstance(o, BaseException)]
    done = await stored(exports, export_id)
    assert done.status is ExportStatus.READY
    assert names(tmp_path) == [done.path]
    data = (tmp_path / str(done.path)).read_bytes()
    rows = data.count(b"\r\n") - 1
    assert rows in (300, 600)  # exactly one delivery's rows
    assert (done.row_count, done.sha256, done.size_bytes) == (
        rows,
        hashlib.sha256(data).hexdigest(),
        len(data),
    )


async def test_a_failed_delivery_never_overrides_a_ready_export(tmp_path: Path) -> None:
    """Of two deliveries where one fails after the other finished, the export stays ``READY``
    with its file; the failure is not recorded over the success."""
    exports = SignallingExports(FakeClock())
    service, _ = new_service(tmp_path, SecondDeliveryFails(exports), exports)
    export_id = await new_export(exports)
    await asyncio.gather(
        service.run_export(export_id, final_attempt=True),
        service.run_export(export_id, final_attempt=True),
    )
    done = await stored(exports, export_id)
    assert (done.status, done.error) == (ExportStatus.READY, None)
    data = (tmp_path / str(done.path)).read_bytes()
    assert done.sha256 == hashlib.sha256(data).hexdigest()
    assert names(tmp_path) == [done.path]


# ------------------------------------------------- a publisher that records late


async def test_a_publisher_that_records_late_still_matches_its_file(tmp_path: Path) -> None:
    """The first delivery to publish stalls before recording until a second one, which saw more
    leads, has published too and is about to record. The first record wins and must describe the
    bytes it points at, whatever the second delivery did meanwhile."""
    exports = HeldFirstRecord(FakeClock())
    service, _ = new_service(tmp_path, DivergingRepo(), exports)
    export_id = await new_export(exports)

    await asyncio.gather(
        service.run_export(export_id, final_attempt=False),
        service.run_export(export_id, final_attempt=False),
    )

    done = await stored(exports, export_id)
    data = assert_record_matches_file(tmp_path, done)
    assert done.row_count == data.count(b"\r\n") - 1
    assert names(tmp_path) == [done.path]  # the refused delivery removed its own file


async def test_two_retries_over_a_leftover_keep_record_and_file_together(tmp_path: Path) -> None:
    """Both retries find the file a dead delivery published but never recorded. Whichever
    records, the record describes the bytes it points at."""
    exports = HeldFirstRecord(FakeClock())
    repo = DivergingRepo()
    service, _ = new_service(tmp_path, repo, exports)
    export_id = await new_export(exports)
    exports.hold = False
    await service.run_export(export_id, final_attempt=False)
    crash_before_recording(exports, export_id)
    exports.hold = True

    await asyncio.gather(
        service.run_export(export_id, final_attempt=False),
        service.run_export(export_id, final_attempt=False),
    )

    done = await stored(exports, export_id)
    data = assert_record_matches_file(tmp_path, done)
    assert done.row_count == data.count(b"\r\n") - 1


# ------------------------------------------------- after a crash between publish and record


async def test_the_next_delivery_records_its_own_file_without_waiting(tmp_path: Path) -> None:
    """A crash between publishing and recording leaves a complete file and a ``RUNNING`` row.
    The next delivery publishes and records its own file at once (here the same bytes, hence
    the same name)."""
    clock = FakeClock()
    service, exports = new_service(tmp_path, SlowRepo(), clock=clock)
    export_id = await new_export(exports)
    await service.run_export(export_id, final_attempt=False)
    first = await stored(exports, export_id)
    crash_before_recording(exports, export_id)

    await service.run_export(export_id, final_attempt=False)

    again = await stored(exports, export_id)
    assert_record_matches_file(tmp_path, again)
    assert (again.sha256, again.path) == (first.sha256, first.path)
    assert clock.sleeps == []
    assert names(tmp_path) == [again.path]  # no temporary file left


def _stamp_workbooks(monkeypatch: pytest.MonkeyPatch, stamp: datetime) -> None:
    """Make openpyxl give every new workbook ``stamp`` as its creation time."""

    class StampedProperties(DocumentProperties):
        def __init__(self, **kwargs: object) -> None:
            passed: dict[str, datetime] = {"created": stamp, "modified": stamp}
            super().__init__(**passed, **kwargs)

    monkeypatch.setattr(openpyxl_workbook, "DocumentProperties", StampedProperties)


async def test_a_retry_after_an_unrecorded_xlsx_succeeds_and_cleanup_removes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review F1: openpyxl stamps every workbook with its creation time, so an XLSX exported
    later never matches a leftover byte for byte. The retry records its own file; the leftover,
    never recorded and so never served, is an orphan for cleanup."""
    clock = FakeClock()
    service, exports = new_service(tmp_path, SlowRepo(), clock=clock)
    export_id = await new_export(exports, ExportFormat.XLSX)
    with monkeypatch.context() as earlier:
        _stamp_workbooks(earlier, DEFAULT_START.replace(tzinfo=None) + timedelta(hours=1))
        await service.run_export(export_id, final_attempt=False)
    leftover = str((await stored(exports, export_id)).path)
    crash_before_recording(exports, export_id)

    await service.run_export(export_id, final_attempt=False)  # exported now, a later time

    again = await stored(exports, export_id)
    assert_record_matches_file(tmp_path, again)
    assert again.row_count == 300
    assert names(tmp_path) == sorted([leftover, str(again.path)])
    old = clock.now().timestamp() - 7200
    for name in names(tmp_path):
        os.utime(tmp_path / name, (old, old))
    assert await service.cleanup_files(clock.now()) == 1
    assert names(tmp_path) == [again.path]
