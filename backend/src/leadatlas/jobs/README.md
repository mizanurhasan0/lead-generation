# leadatlas.jobs

Purpose: the orchestrator, the PostgreSQL task queue, the worker and the job services: the only
package that knows the whole pipeline. Spec: `docs/spec/06-jobs-reliability.md` Part A (and
`01-contracts.md` section 6, normative). May import feature packages (`storage`, `reliability`,
`enrich`); feature packages never import `jobs` (import-linter). Every collaborator arrives through
`Deps`, built by `leadatlas.bootstrap`.

## Public API

| Name | File | What it does |
|---|---|---|
| `JobService(jobs, queue, signals, geocoder, planner)` | `service.py` | `estimate`, `create`, `get`, `list`, `cells`, `cancel`, `resume` (CAS transitions, `prepare_resume`, `run_job` enqueue with dedup key `run_job:<id>`) |
| `JobRunner(deps).run(job_id)` | `runner.py` | One run: plan, collect, detail (`HYBRID`), enrich, score, finish. Same path for first run, crash recovery and resume |
| `Deps`, `Gates` | `deps.py` | Frozen bundle of ports; process-global semaphores |
| `PgTaskQueue` | `queue_pg.py`, `queue_sql.py` | `TaskQueue` + `QueueBackend` on the storage-owned `task_queue` table (`FOR UPDATE SKIP LOCKED`, leases, heartbeat, attempts, backoff, dead letters) |
| `PgJobSignals` | `signals_pg.py` | `JobSignals` over `pg_notify` / one `LISTEN` connection with fan-out and resync |
| `Worker`, `python -m leadatlas.jobs.worker` | `worker.py` | Claim loop with `job` / `aux` slots, heartbeats, lease loss, graceful `SIGTERM` |
| `serve` (the worker process start) | `process.py` | Logging, the container, the schema check (one CRITICAL line and exit 69 when the database cannot be used), signals, the exit status |
| `Maintenance` | `maintenance.py` | `recover_on_start`, periodic repair, worker heartbeat, queue purge, extra chores |
| `TaskRegistry`, `run_job_handler`, `run_canary_handler`, `job_dead_letter` | `tasks.py` | Task names (`TASK_RUN_*`), payload validation, handlers |
| `ExtractorPageAnalyzer` | `page_analyzer.py` | Production `PageAnalyzer` for `DefaultSiteCrawler` over T1.4's extract, rank and tech functions |
| `RebuildableProxyPool` | `proxies.py` | Proxy pool rebuilt at the start of each `run_job` |
| `Container`, `MapsFactory`, `MapsPorts`, `MapsContext`, `Role` | `container.py` | What `bootstrap.build_container` returns; the seam for the maps collectors (the production `MapsFactory` is `bootstrap.build_maps_ports`). Besides the ports it exposes `geocoder`, `exporter` and `canary` for the CLI runtime. `check_schema()` raises `SchemaNotCurrentError` behind head and `StorageError` when the database is unreachable; `aclose()` runs every closer, newest first, even when one raises |

Internal: `context.py` (`StopController`, `ResultBudget`, `ErrorBudget`, `RunContext`), `lease.py`
(the running task's queue lease: its renewal loop, and the flag a lost lease sets so the runner
skips the shutdown cleanup), `watchers.py` (the deadline and cancel watchers of a run), `aio.py`,
`progress.py` (throttled `ProgressTracker`), `events.py` (signal payloads), `block_policy.py`
(guarded calls, rule W, cell retry sequence), `cell_process.py`, `ingest.py`, `stage_*.py`,
`finish.py` (pure finish table and error text).

Statuses are honest: `COMPLETED` only when every cell is `DONE` or `SPLIT` and no stop reason
was raised; a user cancel always ends `CANCELLED`, also one that arrives while the job is being
finished; any other stop gives `PARTIAL` with the first reason, also a deadline that falls
inside scoring; an unexpected exception gives `FAILED` with a redacted `error`.

## Tests

- `make test`: `backend/tests/unit/jobs/` (state machine, worker on an in-memory queue,
  maintenance, progress throttling, block policy, signals, analyzer) and
  `backend/tests/integration/pipeline/` (full pipeline over in-memory repositories with scripted
  collectors, the A5 block timelines with the real breaker, resume after crash, 50 random kill
  points, random-script status property). Time is a `SimClock` that advances only when every
  task waits on it.
- `make test-db`: queue contract tests, `LISTEN`/`NOTIFY`, the API container and the pipeline
  over the PostgreSQL repositories (`backend/tests/integration/pipeline/test_*_pg.py`).
