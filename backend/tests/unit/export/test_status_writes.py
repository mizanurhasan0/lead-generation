"""Status writes of ``ExportRepo`` as the export task uses them (review F2).

The writes are conditional and a ``ready`` record is final (the repository contract suite and
the PostgreSQL tests check the repositories themselves). Here a delivery reads a record just
before another delivery finishes the export, which no read of its own can notice in time.
"""

import asyncio
import hashlib
from pathlib import Path

from leadatlas.domain import ExportStatus
from tests.fakes import FakeClock
from tests.unit.export.service_fakes import (
    DeadSource,
    LaggingReads,
    RacingExports,
    SecondDeliveryFails,
    SlowRepo,
    new_export,
    new_service,
    stored,
)


async def test_a_failure_after_a_lagging_read_cannot_override_a_ready_export(
    tmp_path: Path,
) -> None:
    """Review F2: the failing delivery read ``running`` just before the other one finished the
    export. No read of its own can close that gap, so the write itself refuses to fail a
    ``ready`` export, and the failing delivery ends quietly."""
    exports = RacingExports(FakeClock())
    service, _ = new_service(tmp_path, SecondDeliveryFails(exports), exports)
    export_id = await new_export(exports)
    await exports.set_running(export_id)
    exports.earlier[export_id] = await stored(exports, export_id)  # what it keeps reading

    await asyncio.gather(
        service.run_export(export_id, final_attempt=True),
        service.run_export(export_id, final_attempt=True),
    )

    done = await stored(exports, export_id)
    assert (done.status, done.error) == (ExportStatus.READY, None)
    assert done.sha256 == hashlib.sha256((tmp_path / str(done.path)).read_bytes()).hexdigest()


async def test_an_export_finished_meanwhile_is_not_exported_again(tmp_path: Path) -> None:
    """The export became ``ready`` between this delivery's read and its start mark: the start
    is refused and nothing is streamed or published over the ready file."""
    exports = LaggingReads(FakeClock())
    repo = SlowRepo()
    service, _ = new_service(tmp_path, repo, exports)
    export_id = await new_export(exports)
    await exports.set_running(export_id)
    exports.earlier[export_id] = await stored(exports, export_id)
    await service.run_export(export_id, final_attempt=False)
    ready = await stored(exports, export_id)
    assert ready.path is not None
    before = (tmp_path / ready.path).read_bytes()
    repo.deliveries = 0

    await service.run_export(export_id, final_attempt=False)  # a second, lagging delivery

    assert repo.deliveries == 0
    assert await stored(exports, export_id) is ready  # untouched
    assert (tmp_path / ready.path).read_bytes() == before


async def test_a_second_concurrent_failure_changes_nothing_and_ends_quietly(
    tmp_path: Path,
) -> None:
    """Two deliveries fail at once: the first failure is the record's. The second changes
    nothing (the queue heard the first) and ends quietly."""
    service, exports = new_service(tmp_path, DeadSource())
    export_id = await new_export(exports)
    outcomes = await asyncio.gather(
        service.run_export(export_id, final_attempt=True),
        service.run_export(export_id, final_attempt=True),
        return_exceptions=True,
    )
    errors = [o for o in outcomes if isinstance(o, BaseException)]
    assert len(errors) == 1 and isinstance(errors[0], RuntimeError)
    record = await stored(exports, export_id)
    assert (record.status, record.error) == (ExportStatus.FAILED, "export: RuntimeError")
