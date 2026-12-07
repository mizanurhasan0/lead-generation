"""ExportRepo contract: which records a status write may change (R3 review F2; 05 section 12).

``ready`` and ``expired`` are final: no write changes them. A ``failed`` export keeps its first
error and can still be completed by a delivery that published a whole file. Only ``pending`` and
``running`` exports take a new status from ``set_running`` and ``set_failed``.
"""

import uuid

import pytest

from leadatlas.domain import (
    ExportFile,
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportRepo,
    ExportStatus,
    LeadFilter,
    NotFound,
)
from tests.contract.repos.builders import later
from tests.contract.repos.conftest import Harness

OPEN = (ExportStatus.PENDING, ExportStatus.RUNNING)
UNFINISHED = (*OPEN, ExportStatus.FAILED)
FINAL = (ExportStatus.READY, ExportStatus.EXPIRED)
EVERY = (*UNFINISHED, *FINAL)
FIRST_FILE = "a" * 64
SECOND_FILE = "b" * 64


async def _record(exports: ExportRepo, export_id: ExportId, sha256: str) -> bool:
    """``set_ready`` for a one-row file called ``x.csv``."""
    return await exports.set_ready(
        export_id,
        row_count=1,
        size_bytes=2,
        sha256=sha256,
        path="x.csv",
        expires_at=later(60),
    )


async def _export_in(h: Harness, status: ExportStatus) -> ExportFile:
    """A new export in ``status``, brought there by the repository's own writes where it has
    some for it."""
    record = await h.repos.exports.create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, None)
    if status is ExportStatus.PENDING:
        return record
    await h.repos.exports.set_running(record.id)
    if status is ExportStatus.RUNNING:
        return record
    if status is ExportStatus.FAILED:
        await h.repos.exports.set_failed(record.id, "first error")
    else:
        await _record(h.repos.exports, record.id, FIRST_FILE)
        if status is ExportStatus.EXPIRED:
            await h.set_export_status(record.id, status)
    return record


async def test_set_running_marks_only_open_exports(harness: Harness) -> None:
    exports = harness.repos.exports
    for status in EVERY:
        record = await _export_in(harness, status)
        changed = await exports.set_running(record.id)
        after = await exports.get(record.id)
        assert changed is (status in OPEN), status
        assert after is not None
        expected = ExportStatus.RUNNING if status in OPEN else status
        assert after.status is expected, status
        if status is ExportStatus.FAILED:
            assert after.error == "first error"  # a failed export is not silently re-opened
        if status is ExportStatus.READY:
            assert (after.sha256, after.path) == (FIRST_FILE, "x.csv")


async def test_set_ready_completes_unfinished_exports_and_is_final(harness: Harness) -> None:
    exports = harness.repos.exports
    for status in EVERY:
        record = await _export_in(harness, status)
        changed = await _record(exports, record.id, SECOND_FILE)
        after = await exports.get(record.id)
        assert changed is (status in UNFINISHED), status
        assert after is not None
        if status in UNFINISHED:
            # The file stands on its own: no earlier failure text stays next to it.
            assert (after.status, after.sha256, after.error) == (
                ExportStatus.READY,
                SECOND_FILE,
                None,
            )
        elif status is ExportStatus.READY:
            assert (after.status, after.sha256) == (ExportStatus.READY, FIRST_FILE)  # first stands
        else:
            assert after.status is ExportStatus.EXPIRED


async def test_set_failed_fails_only_open_exports(harness: Harness) -> None:
    exports = harness.repos.exports
    for status in EVERY:
        record = await _export_in(harness, status)
        changed = await exports.set_failed(record.id, "second error")
        after = await exports.get(record.id)
        assert changed is (status in OPEN), status
        assert after is not None
        expected = ExportStatus.FAILED if status in OPEN else status
        assert after.status is expected, status
        if status in OPEN:
            assert after.error == "second error"
        elif status is ExportStatus.FAILED:
            assert after.error == "first error"  # the first failure is the record's
        elif status is ExportStatus.READY:
            assert (after.error, after.sha256) == (None, FIRST_FILE)


async def test_status_writes_on_an_unknown_export_raise_not_found(harness: Harness) -> None:
    exports = harness.repos.exports
    unknown = ExportId(uuid.uuid4())
    with pytest.raises(NotFound):
        await exports.set_running(unknown)
    with pytest.raises(NotFound):
        await _record(exports, unknown, SECOND_FILE)
    with pytest.raises(NotFound):
        await exports.set_failed(unknown, "late failure")
    assert await exports.get(unknown) is None
