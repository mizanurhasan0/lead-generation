# leadatlas.export

Purpose: turn stored leads into CSV, XLSX and NDJSON files. One ordered column registry
(`columns.py`, 79 columns; `COMPACT` = columns 1-21) feeds one `build_row`; three small
writers only encode those rows, so the formats cannot diverge. Webhooks (07 §7) are Phase 2.
Spec: `docs/spec/07-export-cli.md` Part A. Imports only `leadatlas.domain`.

Public API (`leadatlas.export`):

- `COLUMNS`, `ColumnDef`, `columns_for`, `EXPORT_SCHEMA_VERSION`, `build_row`, `row_object`
- `LeadExporter` (the `Exporter` port; streaming, O(batch) memory, no row cap)
- `write_export_to_path` (CLI files: a private, uniquely named hidden temporary file, then an
  atomic publish that never clobbers unless `overwrite=True`; returns `ExportResult`)
- `ExportService` / `ExportServiceDeps`: `handle(payload, attempt=n)` is the `run_export` task
  handler (idempotent), `cleanup_files(now)` the maintenance-loop cleanup
- `encode_csv_text` / `decode_csv_text` (formula guard, Excel text formula), `clean_text`
- naming helpers: `EXTENSIONS`, `MEDIA_TYPES`, `stored_name`, `dedup_key`, `download_filename`

Layout: `values.py` (cleaning, canonical values) · `guard.py` · `columns.py` · `rows.py` ·
`writers/` (`csv.py`, `xlsx.py`, `ndjson.py`) · `exporter.py` · `files.py` · `service.py` ·
`housekeeping.py` (07 §6.3 cleanup).

Files (`files.py`, 07 §6.2 and §6.4): rows go to a temporary file next to the target, named
`<name>.<token>.part` (hidden, so `.<name>.<token>.part`, for CLI files). It is created by
`mkstemp`: mode 0600, `O_CREAT | O_EXCL | O_NOFOLLOW`. Every attempt has its own file, so
concurrent attempts never share one and a user's own `<out>.part` is never written or removed.
When the export is done the file is flushed, given the permissions of a normally created file
(on the open descriptor), fsynced and published: an atomic rename with `overwrite`, otherwise a
no-clobber hard link (an exclusive create where hard links are unsupported), so of two
publishers exactly one wins and a file that appeared after the CLI's pre-flight check is never
replaced.

Concurrent deliveries (`service.py`; the queue delivers at least once): a stored export is named
`<export_id>.<sha256>.<ext>` (`stored_name`), so deliveries that wrote different bytes never
publish onto one file and the recorded checksum always matches the file at the recorded path.
The status writes of `ExportRepo` are conditional and a `ready` record is final, so only the
first delivery changes the record; one whose record is refused removes its own file. Serve
`record.path`; never rebuild the name from id and format.

Housekeeping (`housekeeping.py`) deletes only `<uuid>.<sha256>.<ext>` (and older `<uuid>.<ext>`)
files and temporary files of that shape. A final file is never deleted while it is younger than one hour (it may be publishing
right now), a temporary file once it is older than that, and everything of an export the same
pass did fail as stale (a late delivery may have finished it since it was listed).

Length rule: every text-like cell (text, joined list, JSON text) is capped at `TEXT_CAP` =
32,766 characters in `build_row` (`values.cut_text`), one below Excel's limit so the CSV
apostrophe fits. Lists keep whole items. Cut cells (dropped list items, oversize JSON cells)
are counted and logged as `export.truncated_cells`. Writers never truncate.

Wiring (bootstrap): register the queue task (its name is `jobs.TASK_RUN_EXPORT`; `export`
declares none) with a handler `lambda payload, task: service.handle(payload,
attempt=task.attempt)`; pass the queue backend as `live_tasks` (its `has_live(dedup_key)`
matches `LiveTaskProbe`) and the task's name as `ExportServiceDeps.task`, which the dedup keys
are built from; call `service.cleanup_files(clock.now())` from the maintenance loop.

Tests: `make test` (`tests/unit/export/`). Golden files live in `tests/unit/export/golden/`;
`columns_v1.json` must stay a prefix of the registry. Adding a column means appending it with
`since = EXPORT_SCHEMA_VERSION + 1` and adding a new golden file, never editing an old one.
The 200,000-row memory test (E12) is marked `slow`: `make test-slow`.
