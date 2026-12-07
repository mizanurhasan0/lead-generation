# 11. Quality: tooling, standards, tests, CI

This file defines what "done" means. It applies to every task in [12-tasks.md](12-tasks.md).

## 1. Definition of Done

A task is done only when all of these hold:

1. The code conforms to [01-contracts.md](01-contracts.md) and the module spec. Any deviation is recorded as a contract change request and approved first.
2. `make check` passes locally: format, lint, types, import contracts, unit tests, coverage gate.
3. New behaviour has tests. Bug fixes come with a test that fails before the fix.
4. No network access in tests except those marked `live`. No test depends on wall-clock time or real randomness.
5. Public functions and classes have docstrings that state behaviour, not implementation. Each module folder has a short `README.md` (purpose, public API, how to test).
6. No dead configuration: every setting and every request field is read somewhere and covered by a test.
7. An independent reviewer agent has reviewed the change against the checklist in section 9, and every finding is fixed or explicitly waived by the lead with a reason.
8. The task's acceptance criteria in its module spec are ticked off in the hand-back report with evidence (test names or command output).

## 2. Backend toolchain

| Tool | Configuration |
|---|---|
| `uv` | `backend/pyproject.toml`, `uv.lock` committed; `requires-python = ">=3.13"` |
| ruff format | line length 100 |
| ruff lint | rule sets: `E, F, W, I, B, UP, N, S, C4, SIM, RET, PTH, ASYNC, PL, RUF, TID, ARG, ERA, T20, DTZ, PERF`; `S101` allowed in tests; per-file ignores must carry a comment |
| mypy | `strict = true`, `warn_unreachable = true`, `disallow_any_explicit = false`, plugin `pydantic.mypy`; no `# type: ignore` without an error code and a reason |
| pytest | `asyncio_mode = "auto"`; markers `db` (needs PostgreSQL), `browser` (needs Chrome), `live` (talks to the internet), `slow`; `--strict-markers`; default run excludes `live` |
| coverage | branch coverage; gate 85% for `domain, maps, coverage, enrich, scoring, reliability, export`, 80% for `storage, jobs, api, outreach`; `cli` and `bootstrap` excluded from the gate |
| hypothesis | property tests for grid, parsers, normalisers |
| import-linter | contracts from [00-overview.md](00-overview.md): `domain` is independent; feature modules do not import each other; only `jobs`, `api`, `cli`, `bootstrap` may import several feature modules |
| pre-commit | ruff format, ruff lint, end-of-file, trailing whitespace, large-file guard (500 KB), secret scan |

### Makefile targets

| Target | Does |
|---|---|
| `make setup` | `uv sync`, install pre-commit hooks, `pnpm install` in `frontend/` when it exists |
| `make fmt` | ruff format + ruff lint `--fix` |
| `make lint` | ruff format `--check`, ruff lint, import-linter |
| `make types` | mypy |
| `make test` | pytest excluding `db`, `browser`, `live` and `slow` |
| `make test-slow` | pytest `-m slow` only (excluding `db`, `browser`, `live`); not part of `check` |
| `make test-db` | pytest `-m db` (starts the compose `db` service if needed) |
| `make test-browser` | pytest `-m browser` |
| `make check` | lint + types + test + coverage gate |
| `make smoke` | pytest `-m live` with a tiny real search; manual only |
| `make up` / `make down` | docker compose for db (+ api, worker, frontend once they exist) |
| `make openapi` | export OpenAPI JSON for the frontend type generator |

## 3. Coding standards

- **Size.** Files stay under about 300 lines and functions under about 40. Split by responsibility before reaching the limit.
- **Types.** Everything is annotated. Prefer precise types (`NewType`, enums, frozen models) over `str` and `dict`. `Any` only at untyped library boundaries, isolated in one adapter function.
- **Errors.** No bare `except`. Catch the narrowest exception, add context, and either convert to a result value (remote conditions) or re-raise a `LeadAtlasError` subtype. Nothing is swallowed.
- **Async.** No blocking calls inside `async` functions. CPU-heavy parsing of large payloads runs in a thread via `asyncio.to_thread`. Every `asyncio.create_task` is tracked and awaited or cancelled; use `asyncio.TaskGroup` where possible. Every network call has a timeout.
- **Determinism.** Time and randomness come from `Clock` and `Rng`.
- **Configuration.** No magic numbers. Tunables are settings with names from [01-contracts.md](01-contracts.md) section 7; local constants are named and commented with their source.
- **State.** No module-level mutable state. Dependencies are passed in constructors. The only wiring point is the `bootstrap/` package.
- **Logging.** `structlog` only, no `print`. Never log secrets, proxy credentials, or scraped page bodies.
- **Regex safety.** Every regex applied to remote content has an input length guard, and patterns avoid nested quantifiers.
- **Data honesty.** When evidence is ambiguous, emit `None`, not a guess.
- **Comments.** Explain why, not what. No commented-out code. No `TODO` without an owner or task id.
- **Dependencies.** Permitted licences: MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0 (as an unmodified dependency), plus MIT-0 by lead decision I-5. GPL and AGPL packages are not allowed. Each added dependency is listed in `docs/DEPENDENCIES.md` with its licence and purpose.

## 4. Test strategy

| Level | What | Where | Runs in CI |
|---|---|---|---|
| Unit | Pure logic: parser, path table, grid, extractors, ranking, scoring, breaker, limiter, export formatting | `tests/unit/<module>/` | yes |
| Fixture | Parsers and extractors over saved payloads and hand-written HTML | `tests/unit/` with `tests/fixtures/` | yes |
| Component | One module with fakes for every port it uses | `tests/unit/<module>/` | yes |
| Pipeline | Orchestrator end to end with scripted fakes (no network, no DB) | `tests/integration/pipeline/` | yes |
| Database | Repositories against real PostgreSQL, including concurrency | `tests/integration/db/`, marker `db` | yes (service container) |
| Fake Google | Collectors against a local fake server and Playwright route interception | `tests/integration/google/`, marker `browser` for Playwright ones | yes |
| End-to-end | The real `leadatlas` command as a subprocess against real PostgreSQL, the fake Google server and a fake website server; no real internet | `tests/integration/e2e/`, marker `db` | yes (service container) |
| API | FastAPI app with fake repositories | `tests/integration/api/` | yes |
| Live smoke | One tiny real search and three real websites | marker `live` | never; manual `make smoke` |

### 4.1 Shared fakes (`tests/fakes/`)

Written in task T0.2 and reused by every module. One in-memory implementation per port:

`FakeClock` (manual advance; `sleep` advances time instantly), `FakeRng` (seeded or scripted), `FakeRateLimiter` (records calls), `FakeCircuitBreaker` (scriptable decisions), `FakeProxyPool`, `FakeTaskQueue` (runs inline or records), `ScriptedCollector` (returns a preset `CollectResult` per cell id, including blocks and saturation), `FakeDetailEnricher`, `FakeGeocoder`, `FakeFetcher` (URL to `FetchResult` map; unknown URL gives `DNS_ERROR`), `FakeRenderer`, `FakeSiteCrawler`, `FakeDomainVerifier`, `InMemoryBusinessRepo`, `InMemoryWebsiteRepo`, `InMemoryJobRepo`.

In-memory repositories must implement the same dedup and merge rules as the SQL ones. A shared **repository contract test suite** runs against both implementations.

### 4.2 Fixtures

- `tests/fixtures/google/`: real payloads captured in Phase 0 spikes, trimmed to a few records. They contain public business listings only. Each file has a sidecar `.meta.json` (capture date, query, source type).
- `tests/fixtures/sites/`: hand-written synthetic HTML pages, one behaviour each (see [04-enrich.md](04-enrich.md)).
- Fixtures are never edited to make a test pass; a format change is captured as a new fixture and the old one stays as a regression test until the path table drops support.

### 4.3 Fake Google server

A small Starlette app in `tests/fakes/google_server.py` serving fixture payloads for the fast-search endpoint with scriptable behaviours: paging, short batch, HTTP 429, unusual-traffic HTML, empty result. Browser tests use Playwright `page.route` to fulfil every request from fixtures, so no test opens a real Google URL.

## 5. Frontend toolchain (Phase 2)

| Tool | Configuration |
|---|---|
| pnpm | lockfile committed |
| TypeScript | `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes` |
| ESLint | Next.js core-web-vitals + `@typescript-eslint` strict + `jsx-a11y`; no `any` |
| Prettier | default, with Tailwind plugin |
| Vitest + Testing Library | components and hooks |
| Playwright | end to end with all `/api/**` requests fulfilled from fixtures |
| openapi-typescript | types generated from the backend OpenAPI; generated file is committed and CI fails if it is stale |

## 6. Continuous integration

`.github/workflows/ci.yml` (runs once the owner pushes to GitHub; until then `make check` is the gate):

| Job | Steps |
|---|---|
| `backend-lint` | uv sync, ruff, import-linter, mypy |
| `backend-test` | pytest default set with coverage gate, Python 3.13 and 3.14 |
| `backend-db` | PostgreSQL service container, `pytest -m db` |
| `backend-browser` | install Chrome, `pytest -m browser` |
| `frontend` | pnpm install, lint, typecheck, vitest, build, Playwright e2e (Phase 2) |

## 7. Commits and decisions

- Conventional commit subjects: `feat(maps): …`, `fix(enrich): …`, `test(storage): …`, `docs(spec): …`, `chore: …`.
- One logical change per commit. The lead commits after integration; implementer agents do not commit, push, or create remotes.
- Architecture decisions are recorded as `docs/adr/NNNN-title.md` (context, decision, consequences, alternatives). Planned: ADR-0001 fast-search endpoint viability; ADR-0002 task queue library; ADR-0003 headless versus headed Chrome; ADR-0004 how scroll pagination data is obtained.

## 8. Security checklist (applies to every module that touches the network or user input)

- Outbound requests to user- or web-supplied URLs go through `SafeFetcher` (SSRF protection). No other HTTP client is used for such URLs.
- Secrets come from settings, are typed `SecretStr`, and are encrypted at rest when stored.
- All user input is validated by Pydantic models with length and range limits.
- Exported files guard against spreadsheet formula injection.
- Template rendering is sandboxed and escapes HTML.
- The API binds to `127.0.0.1` by default, requires authentication, and has a CORS allow-list.

## 9. Reviewer checklist

The reviewer agent starts with a fresh context and receives the spec, the contract file, and the diff. It reports findings as: file, line, severity (`blocker`, `major`, `minor`), the problem, and a concrete failing scenario. It checks:

1. **Contract conformance.** Names, fields, types, and semantics match [01-contracts.md](01-contracts.md).
2. **Spec conformance.** Every numbered algorithm step and threshold in the module spec is implemented; no extra behaviour.
3. **Correctness under failure.** Timeouts, empty input, malformed input, partial results, cancellation.
4. **Concurrency.** Shared state, races, unawaited tasks, missing locks, blocking calls in async code.
5. **Data honesty.** No sentinel strings, no guessed values, falsy-but-valid values (0, empty string, False) not dropped by truthiness checks.
6. **Security.** SSRF, injection (CSV, HTML, header), secrets in logs, unbounded input.
7. **Tests.** They assert behaviour (not implementation), cover the acceptance criteria, and would fail if the logic were wrong.
8. **Clean room.** Nothing resembles copied third-party code; structure follows our spec.
9. **Readability.** Naming, size limits, dead code, dead configuration.
