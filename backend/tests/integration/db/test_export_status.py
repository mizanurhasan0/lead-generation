"""``ExportRepo`` status writes on PostgreSQL: conditional updates, also under concurrency (F2).

The repository contract suite checks which records each write may change; this module runs the
same writes against the real server, where two deliveries can interleave at the row level.
"""

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from leadatlas.domain import (
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportRepo,
    ExportStatus,
    LeadFilter,
    NotFound,
)
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import build_repositories
from tests.fakes import FakeClock, FakeRng
from tests.integration.db.pg import make_settings

pytestmark = pytest.mark.db

FIRST_FILE = "a" * 64
SECOND_FILE = "b" * 64
ROUNDS = 10


async def _record(exports: ExportRepo, export_id: ExportId, sha256: str, clock: FakeClock) -> bool:
    """``set_ready`` with a one-row file called after ``sha256``."""
    return await exports.set_ready(
        export_id,
        row_count=1,
        size_bytes=2,
        sha256=sha256,
        path=f"{sha256[:8]}.csv",
        expires_at=clock.now() + timedelta(hours=1),
    )


async def _running_export(exports: ExportRepo) -> ExportId:
    record = await exports.create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, None)
    assert await exports.set_running(record.id) is True
    return record.id


async def test_status_writes_change_only_unfinished_exports(db: Database, clock: FakeClock) -> None:
    exports = build_repositories(db, make_settings(), clock, FakeRng()).exports
    ready_id = await _running_export(exports)
    assert await _record(exports, ready_id, FIRST_FILE, clock) is True
    # Ready is final: a late failure, a late start and a second file all leave it as it is.
    assert await exports.set_failed(ready_id, "late failure") is False
    assert await exports.set_running(ready_id) is False
    assert await _record(exports, ready_id, SECOND_FILE, clock) is False
    ready = await exports.get(ready_id)
    assert ready is not None
    assert (ready.status, ready.sha256, ready.error) == (ExportStatus.READY, FIRST_FILE, None)

    failed = await exports.create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, None)
    assert await exports.set_failed(failed.id, "storage: StorageError") is True
    assert await exports.set_running(failed.id) is False  # a failed export is not re-opened
    assert await exports.set_failed(failed.id, "export: RuntimeError") is False  # first error
    assert await _record(exports, failed.id, SECOND_FILE, clock) is True
    done = await exports.get(failed.id)
    assert done is not None
    assert (done.status, done.sha256, done.error) == (ExportStatus.READY, SECOND_FILE, None)

    expired = await exports.create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, None)
    await _record(exports, expired.id, FIRST_FILE, clock)
    async with db.engine.begin() as conn:
        await conn.execute(
            text("UPDATE export_file SET status = 'expired' WHERE id = :id"), {"id": expired.id}
        )
    assert await exports.set_failed(expired.id, "late failure") is False
    assert await _record(exports, expired.id, SECOND_FILE, clock) is False
    assert await exports.set_running(expired.id) is False
    stale = await exports.get(expired.id)
    assert stale is not None
    assert (stale.status, stale.sha256) == (ExportStatus.EXPIRED, FIRST_FILE)

    unknown = ExportId(uuid.uuid4())
    with pytest.raises(NotFound):
        await exports.set_running(unknown)
    with pytest.raises(NotFound):
        await _record(exports, unknown, FIRST_FILE, clock)
    with pytest.raises(NotFound):
        await exports.set_failed(unknown, "late failure")


async def test_concurrent_file_and_failure_leave_a_ready_export(
    db: Database, clock: FakeClock
) -> None:
    """A delivery that records its file and a delivery that fails, at once: the export ends
    ``ready`` with whole file data, whatever order the server executes them in.

    ``set_failed`` answers True only when it ran first (the later file completes the export);
    otherwise it is refused. ``set_ready`` is allowed from ``running`` and from ``failed``.
    """
    exports = build_repositories(db, make_settings(), clock, FakeRng()).exports
    for _ in range(ROUNDS):
        export_id = await _running_export(exports)
        recorded, failed = await asyncio.gather(
            _record(exports, export_id, FIRST_FILE, clock),
            exports.set_failed(export_id, "late failure"),
        )
        record = await exports.get(export_id)
        assert record is not None
        assert recorded is True
        assert failed in (True, False)
        assert (record.status, record.sha256, record.error) == (
            ExportStatus.READY,
            FIRST_FILE,
            None,
        )


async def test_concurrent_files_record_exactly_one(db: Database, clock: FakeClock) -> None:
    """Two deliveries publish different files at once: the first recorded stands, the second
    is refused, and the record describes the file it names."""
    exports = build_repositories(db, make_settings(), clock, FakeRng()).exports
    for _ in range(ROUNDS):
        export_id = await _running_export(exports)
        first, second = await asyncio.gather(
            _record(exports, export_id, FIRST_FILE, clock),
            _record(exports, export_id, SECOND_FILE, clock),
        )
        assert sorted((first, second)) == [False, True]
        record = await exports.get(export_id)
        assert record is not None
        assert record.status is ExportStatus.READY
        assert record.sha256 in (FIRST_FILE, SECOND_FILE)
        assert record.path == f"{record.sha256[:8]}.csv"  # the file the checksum belongs to
