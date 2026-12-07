# leadatlas.cli

Purpose: the Typer command-line interface (`leadatlas = "leadatlas.cli.main:app"`). Thin: it
builds `JobSpec`s and filters from options, calls the `jobs` facade and repositories, and
renders counts. It holds no pipeline logic.
Spec: `docs/spec/07-export-cli.md` Part B. Imports `leadatlas.domain` and `leadatlas.export`
only (import-linter contract); everything else arrives through `CliFactories`.

Commands: `search`, `estimate`, `jobs list|show|cancel|resume`, `export`, `enrich-site`,
`doctor`, `canary`, `db migrate`; `user create|set-password` exit 64 until Phase 2 (they need
the `User` model and `UserRepo` of 08). Exit codes: 0 completed, 2 partial, 1 failed, 130
cancelled, 64 usage, 65 data, 69 unavailable, 78 config (`exits.py`, the only mapping).

Output hygiene: results on stdout, progress/prompts/logs on stderr; no scraped value is ever
printed (only counts, enums, ids, timestamps, paths and user-typed text). Exceptions:
`enrich-site --show-values`, `jobs show --show-error`, `-v` tracebacks.

Observing (another process runs the job): after 120 s without any change of the job's status or
progress, one warning on stderr says whether a worker heartbeat is current; the CLI keeps
waiting.

Output files (07 §13): without `--out`, `search` and `jobs resume` write
`./leadatlas-<slug>-<first 8 hex of the job id>.<ext>` and `export --job` the same name for
that job. A job that runs again replaces its own file (the printed `Resume with:` hint works
without `--overwrite`). Every other existing file needs `--overwrite`, the default file of
`export --job` included; a symbolic link counts as existing even when dangling, and the check
is made again when the file is published. The directory of the default file must be writable
before a job is created or resumed, and a file name may hold at most 200 bytes. `export --all`
exports the leads that are in area for at least one job; `--include-out-of-area` drops that
filter.

Seam with the composition root (`wiring.py`): `leadatlas.bootstrap` provides
`open_cli_runtime(settings)`, `open_schema_tools(settings)` and `open_diagnostics(settings)`,
each returning an async context manager of `CliRuntime`, `SchemaTools` and `Diagnostics`
(`runtime.py`), and `configure_cli_logging(verbosity)`, which configures the CLI's logging.
A composition root that does not provide one of them makes the commands exit 78 with a clear
message. `open_cli_runtime` raises `StorageError` when the database is unreachable and
`SchemaNotCurrentError` when the schema is not at head: both exit 69, the latter with the hint
`leadatlas db migrate`. `ConfigError` (78) is for invalid settings only.

Shared types (D1, D8): `SchemaNotCurrentError`, `CheckLevel` and `CheckResult` are declared in
`leadatlas.domain` and re-exported by `runtime.py`, so the composition root raises and builds
the very same objects without the CLI and it importing each other.

Logging: the CLI has no logging of its own. `configure_cli_logging` in the composition root
calls `reliability.configure_logging` (JSON lines with redaction) on stderr: warnings by
default, info with `-v`, debug with `-vv`. Stdout is for command output only.

Layout: `main.py` (app, exit mapping) · `runtime.py` (ports, `CliRuntime`, `CliFactories`) ·
`wiring.py` (defaults) · `options.py`, `specs.py`, `params.py` (options) · `flow.py`
(run/observe, export, summary) · `render.py`, `render_jobs.py`, `progress.py`, `stats.py` ·
`commands/`.

Tests: `make test` (`tests/unit/cli/`, Typer `CliRunner` with a fake runtime built from
`tests/fakes/`; no network, no database). The real seam (the CLI over the real composition
root, without a database) is tested in `tests/unit/jobs/test_cli_seam.py`.
