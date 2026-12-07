# LeadAtlas

LeadAtlas is a B2B lead-generation application. It collects public business listings for
keywords over a geographic area, crawls each business website for official contact details,
scores the resulting leads, and exports them. Today the product is the `leadatlas` command
line; the HTTP API and the web dashboard are Phase 2 and do not exist yet.

The engineering specification is the single source of truth: see
[docs/spec/00-overview.md](docs/spec/00-overview.md).

## Quick start

Requirements: Python 3.13+, [uv](https://docs.astral.sh/uv/), Docker (only for the database)
and Google Chrome (a search can drive the installed browser). Run every command from the
repository root. `make setup` installs the `leadatlas` command into `backend/.venv/bin/`; the
steps below run it with `uv run --project backend`, which keeps the working directory at the
repository root.

```sh
# 1. Get a copy. The repository is local only today (no remote): copy or clone it,
#    then open a shell in its root.
# 2. Configure and install.
cp .env.example .env       # settings and PostgreSQL credentials; adjust the values
make setup                 # uv sync + pre-commit hooks
# 3. Start PostgreSQL.
make up                    # docker compose up -d --wait db
# 4. Apply the database schema and check the setup.
uv run --project backend leadatlas db migrate
uv run --project backend leadatlas doctor
# 5. Run a search. It talks to the real Google Maps; --yes skips the confirmation.
uv run --project backend leadatlas search "coffee shop" --city "Austin" --country US --yes
make down                  # stop PostgreSQL
```

Settings are read from environment variables with the prefix `LEADATLAS_`; a `.env` file in
the working directory supplies lower-priority values, and an environment variable always
overrides it. Docker compose reads the same `.env` for its own `POSTGRES_*` values.

A search prints an estimate and runs the job. By default its export is written to the
working directory as `leadatlas-<slug>-<suffix>.<ext>` (`default_out` in
`backend/src/leadatlas/cli/options.py`), so with the command above the file lands in the
repository root; `--out FILE` and `--format xlsx` choose another file or format. Keep a first
run small with `--max-results 20`. A job that stops early ends `partial` with a stated reason
and keeps its rows; `leadatlas jobs list` and `leadatlas jobs resume <id>` list and finish
jobs.

A second free source, [Overture Maps](https://docs.overturemaps.org/guides/places/), is loaded
per city (about a minute for Dhaka) and merged with the Google leads on the lead board:

```sh
uv run --project backend leadatlas overture import --city Dhaka --country BD
```

Tests: `make check` (format, lint, import contracts, types, tests, coverage gate),
`make test-db` (PostgreSQL tests; starts the database if needed) and `make test-browser`
(real Chrome, all traffic from fixtures). `make help` lists every target.

## Layout

- `backend/` - Python package `leadatlas` (`src/` layout) and its tests
- `docs/spec/` - normative specification; `_reviews/decisions-phase1.md` records every lead
  decision and overrides spec text
- `docs/` - `adr/` (decisions on Google Maps), `PLAN.md`, `DEPENDENCIES.md`, and `research/`,
  which is not read while building code (clean room)
- `spikes/` - Phase 0 experiments on Google Maps data, not shipped; results in `findings.md`
- `Makefile`, `docker-compose.yml`, `.env.example` - developer entry points, the PostgreSQL
  service, the configuration template
