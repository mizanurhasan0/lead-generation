# leadatlas.storage

Purpose: PostgreSQL schema (Phase 1 tables), repositories for every Phase 1 storage port, the
dedup identity and merge policy, signed keyset paging and Alembic migrations.
Spec: `docs/spec/05-storage.md`. Imports only `leadatlas.domain`.

Public API (for `bootstrap.py` and tests only): `Database`, `create_database`, `Repositories`,
`build_repositories`, the `Pg*Repo` classes, `SecretBox`, `run_migrations`, `downgrade`,
`head_revision`, `current_revision`, `upgrade_sql`, `check_schema_current`.

`check_schema_current(engine)` raises the domain's `SchemaNotCurrentError` ("run `leadatlas db
migrate`") when the database is not at the head revision. The application never migrates on
start; `leadatlas db migrate` does (the composition root reaches for `head_revision`,
`current_revision`, `upgrade_sql` and `run_migrations` through this package).
`upgrade_sql(url=None)` renders the upgrade to head in Alembic's offline mode: nothing is
applied and no connection is made; without a URL the application's own dialect is assumed.

Connections: every pooled connection is opened in one place, `db.connected(engine)`. A URL the
driver cannot use surfaces there as a plain `TypeError`, `ValueError` or `OverflowError` and
becomes `StorageError` (never retried); a URL no engine can be built from is a `ConfigError`
whose text never repeats the URL. `db_connect_timeout_s` (seconds, default 10) bounds every
connection attempt, the `LISTEN` connection included.

Layout: pure rules in `identity.py`, `merge.py`, `website_rules.py`, `job_rules.py`,
`cursor.py` (also used by the in-memory fakes in `tests/fakes/repos*.py`); table classes in
`tables/`; explicit mappers in `mappers/`; one repository per port; `migrations/versions/0001_initial.py`.

Tests:
- `make test`: unit tests (`tests/unit/storage`, pure rules plus repository control flow on a
  scripted connection) and the contract suite against the fakes (`tests/contract/repos`).
- `make test-db`: the same contract suite against PostgreSQL plus `tests/integration/db`
  (concurrency, migrations, statement counts, streaming, purges). Set
  `LEADATLAS_TEST_DATABASE_URL`; without a server the `db` tests skip, with
  `LEADATLAS_REQUIRE_DB=1` (or `CI`) they fail.
