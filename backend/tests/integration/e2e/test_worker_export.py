"""An export run as a task and delivered by the real worker (07 section 6.2; marker ``db``).

Scenario 9 of the handoff. The export record and its ``run_export`` task are stored through the
product's repositories, as the Phase 2 API will store them; the real worker process
(``python -m leadatlas.jobs.worker``) then claims the task, writes the file and marks the record
``ready``. Delivery is at least once, so a second delivery must change nothing. The worker logs
JSON lines on its standard output; that log is read like any other output of a process.
"""

import functools
import hashlib
from collections.abc import Sequence

import pytest
from sqlalchemy.engine import RowMapping

from leadatlas.domain import ExportFile, ExportFormat, LeadFilter
from leadatlas.export import dedup_key
from leadatlas.jobs.tasks import TASK_RUN_EXPORT
from tests.integration.e2e import exports
from tests.integration.e2e.scenario import E2e
from tests.integration.e2e.seed import LEAD_NAME, Store, place_id, request_export, seed_leads
from tests.integration.e2e.waiting import wait_until

pytestmark = pytest.mark.db

LEADS = 25
DELIVERY_TIMEOUT_S = 60.0
STOP_TIMEOUT_S = 40.0
"""The worker stops claiming at once and has ``shutdown_grace_s`` (25 s) to end its handlers."""
FINISHED = frozenset({"ready", "failed"})
EXPORT_ROW = (
    "SELECT status, row_count, size_bytes, sha256, path, error FROM export_file WHERE id = :id"
)
DONE_DELIVERIES = "SELECT count(*) FROM task_queue WHERE task = 'run_export' AND status = 'done'"


def finished(rows: Sequence[RowMapping]) -> bool:
    return bool(rows) and str(rows[0]["status"]) in FINISHED


async def delivered(e2e: E2e, export: ExportFile, what: str) -> RowMapping:
    """The export's row once the worker ended it (either way); fails naming ``what`` otherwise."""
    rows = await wait_until(
        functools.partial(e2e.db.rows, EXPORT_ROW, id=export.id),
        finished,
        timeout_s=DELIVERY_TIMEOUT_S,
        what=what,
    )
    return rows[0]


def leads_of(e2e: E2e, name: str) -> Sequence[exports.Row]:
    path = e2e.tmp / "exports" / name
    if name.endswith(".xlsx"):
        return exports.xlsx_rows(path)
    if name.endswith(".ndjson"):
        return exports.ndjson_rows(path)
    return exports.csv_rows(path)


def assert_file_matches_record(e2e: E2e, row: RowMapping) -> None:
    file = e2e.tmp / "exports" / str(row["path"])
    data = file.read_bytes()
    assert row["size_bytes"] == len(data)
    assert row["sha256"] == hashlib.sha256(data).hexdigest()
    leads = leads_of(e2e, file.name)
    assert len(leads) == row["row_count"] == LEADS
    assert sorted(exports.column(leads, "place_id")) == sorted(place_id(n) for n in range(LEADS))
    assert set(exports.column(leads, "name")) == {LEAD_NAME.format(n=n) for n in range(LEADS)}
    assert all(lead["in_area"] in {True, "true"} for lead in leads)
    assert sorted(p.name for p in file.parent.iterdir()) == [file.name]  # no part file is left


@pytest.mark.usefixtures("guard")  # the worker is the process that runs searches
@pytest.mark.parametrize("fmt", [ExportFormat.CSV, ExportFormat.XLSX, ExportFormat.JSON])
async def test_worker_delivers_a_queued_export(e2e: E2e, fmt: ExportFormat) -> None:
    async with Store(e2e.database_url, e2e.tmp) as store:
        job = await seed_leads(store, LEADS)
        export = await request_export(store, LeadFilter(job_id=job.id, in_area=True), fmt)
    worker = await e2e.worker()
    try:
        row = await delivered(e2e, export, "the worker delivering the export")
    finally:
        stopped = await worker.terminate(STOP_TIMEOUT_S)
    assert stopped.code == 0, stopped.text
    assert '"event": "task.claimed"' in stopped.out and '"task": "run_export"' in stopped.out
    assert row["status"] == "ready", (stopped.text, row)
    assert row["error"] is None
    assert_file_matches_record(e2e, row)
    assert await e2e.db.count("SELECT count(*) FROM task_queue WHERE status <> 'done'") == 0


@pytest.mark.usefixtures("guard")  # the worker is the process that runs searches
async def test_a_redelivered_export_task_writes_nothing_again(e2e: E2e) -> None:
    async with Store(e2e.database_url, e2e.tmp) as store:
        job = await seed_leads(store, LEADS)
        export = await request_export(
            store, LeadFilter(job_id=job.id, in_area=True), ExportFormat.JSON
        )
    worker = await e2e.worker()
    try:
        first = await delivered(e2e, export, "the first delivery")
        assert first["status"] == "ready", worker.text
        async with Store(e2e.database_url, e2e.tmp) as store:
            key = dedup_key(TASK_RUN_EXPORT, export.id)
            payload = {"export_id": str(export.id)}
            await store.queue.enqueue(TASK_RUN_EXPORT, payload, dedup_key=key)
        _ = await wait_until(
            functools.partial(e2e.db.count, DONE_DELIVERIES),
            lambda done: done == 2,
            timeout_s=DELIVERY_TIMEOUT_S,
            what="the worker completing the second delivery",
        )
    finally:
        stopped = await worker.terminate(STOP_TIMEOUT_S)
    assert stopped.code == 0, stopped.text
    assert stopped.out.count('"event": "export.duplicate_delivery"') == 1, stopped.text
    assert_file_matches_record(e2e, first)  # the file, its name and the record are unchanged
    rows = await e2e.db.rows(EXPORT_ROW, id=export.id)
    assert (rows[0]["status"], rows[0]["sha256"]) == ("ready", first["sha256"])
