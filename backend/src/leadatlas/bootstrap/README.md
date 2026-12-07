# leadatlas.bootstrap

Purpose: the composition root (06 A9, 07 section 16): the one place where every port is wired
to its real implementation. The import path is `leadatlas.bootstrap` (a package since R5).
`cli.wiring` reaches its three entry points and its logging by name; this package never imports
`leadatlas.cli`. The types the two share (`SchemaNotCurrentError`, `CheckLevel`, `CheckResult`;
D1 and D8) are declared in `leadatlas.domain`, and `cli.runtime.CliRuntime` mirrors
`bootstrap.CliRuntime` field for field (`test_runtime_has_the_same_fields_as_the_cli_runtime`).

## Public API

| Name | File | What it does |
|---|---|---|
| `build_container(settings, role, *, maps=build_maps_ports)` | `__init__.py`, `pipeline.py` | `role` in `worker`, `api`, `cli`. Every role gets time, the database, the repositories, the queue, the signals, the rate gates, the geocoder and the job service. `worker` and `cli` also get the pipeline (`deps`, `runner`), the exporter, the canary runner, the task registrations (`run_job`, `run_canary`, `run_export`) and the maintenance chores. Nothing connects or launches at build time |
| `build_maps_ports(context, *, launcher=None, transport=None)` | `maps_ports.py` | The production `MapsFactory`: `FastCollector`, `BrowserCollector`, `HybridCollector` (over that same browser collector, so `HYBRID` keeps its fallback, X9), `GoogleDetailEnricher` and one `BrowserManager`, all on `maps_google_origin` (the real Google by default; the offline tests point it at their fake server). `MapsPorts.aclose` closes the transport first, then the browser and its driver. The two keyword arguments are the seams of tests |
| `run_export_handler(service)` | `export_task.py` | The `run_export` handler: `service.handle(payload, attempt=task.attempt)`, with the queue's log context bound. `build_exporter` and `build_export_service` build the exporter from `export_batch_rows` / `export_csv_excel_text` and the service from the container's repositories, queue (the live-task probe) and clock |
| `open_cli_runtime(settings)` | `__init__.py`, `cli_runtime.py` | Async context manager of `CliRuntime` over a `cli` container. `ConfigError` only for bad settings; `StorageError` when the database is unreachable; `SchemaNotCurrentError` when the schema is behind head. Everything the container opened is closed on exit, also when no runtime was yielded |
| `configure_cli_logging(verbosity)` | `cli_logging.py` | The CLI's logging, which lives in `reliability`: `configure_logging` on stderr with WARNING for 0, INFO for 1 and DEBUG for 2 or more `-v`. The CLI may not import `reliability`, so it obtains this by name like the entry points |
| `open_schema_tools(settings)` | `schema_tools.py` | `AlembicSchemaTools` for `leadatlas db migrate`: `head_revision` and `upgrade_sql` are offline and need no database, not even a configured one; `current_revision` and `upgrade` build the engine on first use and are `ConfigError` without `database_url`. An unreachable database is `StorageError` |
| `open_diagnostics(settings)` | `diagnostics.py` | `DoctorDiagnostics` for `leadatlas doctor`: database (`SELECT 1`, version 16 or newer), migrations (current against head, with the `leadatlas db migrate` hint), Chrome (installed Chrome, headless, `about:blank`) and DNS (the Google and Nominatim hosts, one MX lookup), through `dns_server` when one is configured, else the system resolvers. A probe reports `CheckResult` and never raises; a missing `database_url` is reported, not raised |

Re-exported for the tests and for `jobs.worker`: `Container`, `MapsContext`, `MapsFactory`,
`MapsPorts`, `Role` (all from `jobs/container.py`).

The maintenance chores of a `worker` container, in order: `canary` (schedule), `breaker_sweep`,
`export_cleanup` (`ExportService.cleanup_files(clock.now())`, 07 section 6.3).

Layout: `__init__.py` (the entry points and the task registrations), `pipeline.py` (the base
container and the pipeline), `maps_ports.py`, `export_task.py`, `cli_runtime.py`,
`cli_logging.py`, `schema_tools.py`, `diagnostics.py`. Every module is imported only by
`__init__.py` and tests.

## Tests

- `make test`: `backend/tests/unit/jobs/test_bootstrap.py` (roles, registry, chores),
  `test_maps_factory.py`, `test_export_task.py`, `test_container.py` (schema check, closing
  order), `test_cli_seam.py` (the three entry points without a database; browser and DNS probes
  scripted), `test_page_analysis_wiring.py` (the crawler gets `ExtractorPageAnalyzer` and parses
  off the event loop). `test_cli_seam.py` also drives the real CLI (`doctor`, `jobs list`) over
  the real composition root.
- `pytest -m db`: `backend/tests/integration/pipeline/test_bootstrap_pg.py` and
  `test_bootstrap_seam_pg.py` (the runtime, the schema tools and the diagnostics against
  PostgreSQL at head and behind it).
