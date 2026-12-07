# LeadAtlas: handoff plan for the remaining work

Paste this whole document to any coding agent. It is self-contained: it says what exists, what is left, in what order, with what rules and how to prove each step is done. No coding is done by this document; it only describes the work.

---

## 0. What LeadAtlas is

A from-scratch B2B lead-generation app. It collects public business listings from Google Maps, visits each business website to find emails, phones and social profiles, verifies and scores them, and exports or emails them. Python 3.13+ backend (FastAPI later, Playwright, PostgreSQL), Next.js dashboard later. Runs on the owner's Mac for now (Docker Compose), built to move to a server unchanged. Markets: international and Bangladesh. No proxies are available; it must work without them.

Project root: `/Users/pylot/Downloads/leadatlas` (git repo, branch `main`, local only; never add a remote, never push).

## 1. Rules that are never broken

1. **Clean room.** The code is original. Reference projects were studied for ideas only. Do not read `docs/research/` if you are building code, and never open or copy any third-party scraper source. Ordinary libraries are fine if the licence is MIT, BSD, Apache-2.0, ISC, PSF or MPL-2.0 (unmodified). No GPL or AGPL packages.
2. **Never solve or click through CAPTCHAs, Turnstile or any bot challenge.** On a block the system stops that target, backs off, and reports the reason.
3. **No user-agent or fingerprint spoofing.** Chrome is driven as installed, headed and off-screen (headless Chrome shows Google a "limited view" with no review counts). The fast HTTP path sends the installed Chrome's own UA string, no cookies, no TLS impersonation.
4. **Business data only.** Never store reviewer names or avatars, review text, or owner personal data.
5. **Honest results.** A job that stopped early is `PARTIAL` with a stop reason, never `COMPLETED`. Unknown is `None`, never "N/A". A failed check is never reported as a negative.
6. **Be gentle with Google.** Any real-traffic experiment: at most a handful of page loads and requests, 3 to 6 seconds apart, one at a time, stop at the first block signal. No test in CI ever touches the real internet.
7. **Outreach must be compliant by construction** (Phase 3): unsubscribe link, suppression checked at send time, rate caps.
8. **Do not commit or push unless the lead tells you to.** The lead commits after review.

## 2. How to read the project

Read in this order before touching anything:

1. `docs/spec/00-overview.md` (rules, layering, layout)
2. `docs/spec/01-contracts.md` (the normative contract: models, ports, pipeline, settings)
3. `docs/spec/11-quality.md` (Definition of Done, tooling, reviewer checklist)
4. `docs/spec/12-tasks.md` (task rules)
5. `docs/spec/_reviews/decisions-phase1.md` (every decision made; later entries override earlier spec text)
6. the module spec for your task: `02-maps`, `03-coverage-scoring`, `04-enrich`, `05-storage`, `06-jobs-reliability`, `07-export-cli`; later phases `08-api`, `09-frontend`, `10-outreach`
7. `spikes/findings.md` and `docs/adr/0001, 0003, 0004` (verified facts about Google)
8. each module's `README.md` under `backend/src/leadatlas/<module>/`

Layering (enforced by import-linter): `domain` imports nothing; feature modules import `domain` only; `jobs`, `api`, `cli`, `bootstrap` wire things together; `cli` reaches the pipeline only through `bootstrap`.

Commands (run from the project root):

| Command | Purpose |
|---|---|
| `make check` | format, lint, import contracts, mypy strict, tests, coverage gates. Must be green before any hand-back |
| `make test-browser` | real headed off-screen Chrome tests, all traffic from fixtures |
| `make test-db` | PostgreSQL tests. Needs Docker running; if a second compose project fights over port 5432, run the db tests directly: `LEADATLAS_REQUIRE_DB=1 uv run --directory backend pytest -m db` against the already running `leadatlas-db-1` |
| `docker compose up -d db` | start PostgreSQL 16 on 127.0.0.1:5432 |

Quality bar: files under about 300 lines, functions under about 40, full type annotations, docstrings on public items, no module-level mutable state, time/randomness only through injected `Clock`/`Rng`, no real sleeps in tests, no network in tests, coverage 85 percent (80 percent for storage/jobs/api/outreach). Every fix ships with a test that fails before the fix.

## 3. Current state (verified)

**Merged on `main` and green** (about 2028 tests pass, 139 real-PostgreSQL tests pass, 19 real-Chrome tests pass):
domain, maps parser + `pb` builder, coverage + scoring, enrich (SafeFetcher with SSRF guard, renderer with per-render egress proxy, crawler, extractors, ranking, verify, tech), reliability (rate limiter, circuit breaker, proxy pool, canary, health, logging), storage (schema, repositories, read model, contract suite), egress security fixes (WebRTC UDP blocked, one request per proxy connection, per-render credentials).

**Built but NOT merged** (committed on branches in git worktrees under `/Users/pylot/Downloads/leadatlas/.claude/worktrees/`). Each had an independent review that returned required fixes. Partial fix work exists as uncommitted changes in two of them; inspect with `git status` and `git diff` before continuing, and do not discard it blindly.

| Task | Branch / worktree dir | Committed | Review verdict | State of fixes |
|---|---|---|---|---|
| T2.1 Maps collectors | `worktree-agent-a5075ae7c84d41ec1` / `agent-a5075ae7c84d41ec1` | `450b4d3` | CHANGES REQUIRED (5 major, 14 minor) | not started |
| T2.2 Jobs + bootstrap | `worktree-agent-a21e62775720da021` / `agent-a21e62775720da021` | `3bc135b` | CHANGES REQUIRED (2 major, 6 minor) | partial, about 21 uncommitted files |
| T2.3 Export + CLI | `worktree-agent-a06d4e8f24d9b0e26` / `agent-a06d4e8f24d9b0e26` | `8d2e2e5` | APPROVE WITH MINOR FIXES (1 major, 8 minor) | partial, about 23 uncommitted files |

Not started at all: integration (wiring), end-to-end tests, the first real Google run, Phase 2 (API, dashboard), Phase 3 (outreach).

Important: the product cannot yet fetch a single real lead from the command line. That needs R1 to R6 below.

## 4. Remaining work, in order

Do R1, R2, R3 in parallel (disjoint folders), then R4, R5, R6, R7, R8. Phases 2 and 3 come after Phase 1 acceptance.

### R1. Fix the maps collectors (T2.1)

Work in the T2.1 worktree. Owns: new files under `backend/src/leadatlas/maps/`, `maps/__init__.py`, `maps/README.md`, `backend/tests/unit/maps/` new test files, `backend/tests/integration/google/`, `backend/tests/fakes/google_server.py`. Do not edit existing parser/paths/pb files or `domain/`.

Lead decisions already taken:
- (a) Limited view is a warning only. **Remove the relaunch** feature completely.
- (b) A consent page outside the 12-language table stays a `CONSENT_WALL` (never guess a button, never press accept). Document this as an accepted deviation from 02 §7 step 1.
- (c) Text block markers ("unusual traffic", captcha) apply only to non-Maps documents or to the `<title>` and `/sorry/` URL, so a business named "Unusual Traffic Bar & Grill" is never a block.
- (d) After a failed empty-guard control search, latch the anomaly: later empty cells stay `EMPTY_ANOMALY` blocks until a control search passes.

Major fixes:
1. `browser_collector.py` limited-view relaunch: remove it; places gathered must always be returned, and concurrent searches must never be killed by a relaunch.
2. `harvest.py` / `browser_collector.py`: `TaskGroup` wraps errors in `ExceptionGroup`. A closed page must come back as warning `cancelled` with what was gathered; `FormatChanged` from `parse_place` must propagate as the bare exception.
3. `scroll.py`: `feed_without_cards` must require the feed to be present and cards never greater than zero; a failed read mid-scroll must not become an `EMPTY_ANOMALY` block.
4. `scroll.py`: collect-budget exhaustion needs its own cause in the never-saturated set, with an `incomplete:*` warning. A budget stop with at least threshold/2 places must not be saturated.
5. `hybrid.py`, `kill_switch.py`, `detail.py`: a probe slot can stay taken forever if the probe is cancelled or raises anything but `FormatChanged`. Release in `try/finally` on every non-verdict exit; test cancel and arbitrary exceptions.

Minor fixes:
6. `transport.py`: catch `httpx.RequestError` (for example `DecodingError`), not only `TransportError`.
7. In-page fetch timeout versus the 10 s `evaluate` cap: make the page-side timeout smaller so slow answers map to TIMEOUT, and abort the abandoned fetch before retrying.
8. `transport_page.py`: a consent wall on the in-page home page must be a `CONSENT_WALL` block (context retired), not CONNECTION with retries.
9. `consent.py`/`page_scripts.py`: re-verify the normalised label of the element at the chosen index, and that it is a reject-type label, immediately before clicking.
10. `browser_manager.py`: `_release()` must run even if cancellation hits `_close_pages()`; the in-page transport's permanent session must not keep the active count above zero forever.
11. On `PageClosedError` do not report the proxy as `ok=True`.
12. `capture.py`: `wait_inflight` must wait for matching requests still in flight; dedupe the captured preload against the state blob so `pages_fetched` is not off by one.
13. `detail.py`/`detail_rules.py`: with several name-only candidates in range, emit nothing.
14. Anemic-state reload must not depend on the first-sighting card count.
15. Links-mode harvest must stop at `max_results` and after a `MAX_RESULTS` stop.
16. `page_reader.py`: wait loops must use the injected `Clock` for elapsed time so `feed_wait_s`/`state_wait_s` hold; enforce the collect budget outside scrolling too.

Also: add the new setting `maps_detail_preview_enabled: bool = False` to the maps settings group (contract change, see R5); update `maps/README.md` with the accepted deviations (b), (c), (d). The reviewer found none of the major defects covered by tests; add tests that reach them (scripted page returning `None` metrics mid-scroll, closing a page inside the task group, exhausting the budget with at least threshold/2 places, cancelling a hybrid or kill-switch probe).

Done when: `make check` and `make test-browser` are green, each item has a test that failed before, no real Google traffic anywhere in tests.

### R2. Fix jobs and bootstrap (T2.2)

Work in the T2.2 worktree. Owns: `backend/src/leadatlas/jobs/**`, `backend/src/leadatlas/bootstrap.py`, `backend/tests/unit/jobs/**`, `backend/tests/integration/pipeline/**`. Reviewer probe scripts: `/private/tmp/claude-501/probe/test_probe_score.py` and `test_probe_fence.py` (may be gone after a reboot; recreate the scenarios from the descriptions).

Major:
- **M1** `runner.py`: after a hard `MAX_DURATION` stop the hard flag stays set and scoring is cancelled at its first real await. Scoring must run after every stop except `CANCELLED`. Do not race scoring against the hard event. Test with a repository that really yields (for example `score_profiles.list` yielding 20 times) and assert all scores are written.
- **M2** queue lease fencing: (a) guard `complete`, `fail` (retry/dead) and `release` with `locked_by = :worker AND status = 'running'`, so a stale worker cannot release or complete a row another worker owns (reproduced: a third worker received the task with `attempt=2`). (b) Measure heartbeat loss from the last successful renewal, give heartbeat calls a timeout, cancel the handler well before `locked_until`. (c) When the lease was lost, do not run the shutdown cleanup that resets running cells (the new owner is collecting them).

Minor:
- m1 `block_policy.py`: record the breaker and block-event outcome before ingest can raise `CellIngestFailed`.
- m2 `cell_process.py`: replaying a split after a crash must not count already-added children against `max_cells`; the parent must end `SPLIT` with no truncation reason.
- m3 `ingest.py`: reserve the `max_results` budget atomically so concurrency above one cannot exceed it.
- m4 `stage_collect.py`/`stage_detail.py`: record drift in a `finally` so hard stops and exceptions still record it.
- m5 worker start-up error must name the missing `maps` factory and how to supply it (this goes away in R5).
- m6 `page_analyzer.py`: never run `parse_page` on the event loop; use `asyncio.to_thread` or pre-warm the cache.

Done when: `make check` green and the db suite green (run directly against the running `leadatlas-db-1`, do not start a second compose db from the worktree).

### R3. Fix export and CLI (T2.3)

Work in the T2.3 worktree. Owns: `backend/src/leadatlas/export/**`, `backend/src/leadatlas/cli/**`, `backend/tests/unit/export/**`, `backend/tests/unit/cli/**`, `backend/tests/fixtures/export/**`.

1. (major) Schema behind head must exit 69 with the hint `leadatlas db migrate`, not 78.
2. `housekeeping.py`: orphan cleanup can delete a just-finished export. Skip final files newer than the cleanup start or add a grace period.
3. `export --all` must default to `in_area=True` unless `--include-out-of-area`.
4. The printed resume hint must work (the default output file already exists), and the default output path must be checked writable before the job is created so no `PENDING` job is orphaned.
5. Cap the joined list text so XLSX never silently truncates at 32,767 characters while CSV/NDJSON differ; one cap rule for all formats.
6. Cap text at 32,766 before adding the formula-guard apostrophe.
7. Two concurrent deliveries of one export share a part file: give each attempt its own part file name; publishing must be safe so only one wins.
8. Part files: mode 0600, `O_EXCL | O_NOFOLLOW`; never truncate or delete a user's own `<out>.part`; re-check the overwrite guard at publish time.
9. Bring the streaming memory test in line with the spec (200,000 rows per format, growth measured between 50k and 200k) under the `slow` marker, plus a `make test-slow` target.

Done when: `make check` and `pytest -m slow` (export, cli) are green.

### R4. Independent re-review of R1, R2, R3

Use a fresh agent per module that did not write the code. Give it only the spec and the diff, not the author's reasoning. Required checks come from `docs/spec/11-quality.md` section 9 (contract and spec conformance, failure paths, concurrency, data honesty, security, test strength, clean room, readability). The reviewer must run `make check` in the worktree, may write throwaway probes only outside the repo (for example under `/private/tmp/claude-501/`), and reports findings as file:line, severity, concrete failing scenario, then a verdict. For R1 the reviewer must make no request to real Google. Loop fix, re-review until the verdict is APPROVE or APPROVE WITH MINOR FIXES that are then applied.

### R5. Merge, then integration wiring

Merge each approved branch into `main` with `git merge --no-ff`. Expect conflicts in `backend/pyproject.toml` and `backend/uv.lock`: combine the dependency lists by hand (keep all additions), then `git checkout --theirs backend/uv.lock && (cd backend && uv lock)`. After each merge run `make check`; after all, run the db suite and `make test-browser`. Remove merged worktrees (`git worktree remove --force`) and branches.

Then wire everything in `backend/src/leadatlas/bootstrap.py` and `jobs/container.py`:
1. Maps factory: `build_container(settings, role, maps=MapsFactory)` must build the real fast, browser and hybrid collectors, the detail enricher, `BrowserManager`/`BrowserLifecycle`, and `collectors[spec.collect_mode]` so `HYBRID` keeps its browser fallback. Remove the default factory that raises `ConfigError`.
2. CLI seam (from `cli/wiring.py`): bootstrap must export `open_cli_runtime(settings)`, `open_schema_tools(settings)`, `open_diagnostics(settings)`, each an async context manager. `open_cli_runtime` returns the runtime with `job_service`, `runner`, `jobs`, `businesses`, `exporter` (built from `export_batch_rows`, `export_csv_excel_text`), `crawler`, `health`, `canary`, `geocoder`. Database unreachable maps to exit 69; schema not at head maps to exit 69 with the migrate hint. `open_diagnostics` must work when the database is down and must never print the database password.
3. Export task: build `ExportService` with its deps, register `TASK_RUN_EXPORT` on the registry with a handler calling `service.handle(payload, attempt=task.attempt)`, and append `cleanup_files(clock.now())` to the maintenance chores.
4. Production `PageAnalyzer` adapter is in `jobs/page_analyzer.py`; confirm the crawler gets it and that parsing runs off the event loop. Unify the two registrable-domain implementations (`enrich/fetch/urls.py` is the one; make `enrich/extract/suffix.py` delegate).
5. Replace the CLI's ad-hoc logging with `reliability.configure_logging`.
6. Contract and settings follow-ups to record in `01-contracts.md` and the decisions log: `maps_detail_preview_enabled` setting; optional `JobSignalType.RESYNC`; promote `SimClock` and the scripted fakes from `tests/integration/pipeline/` into `tests/fakes/` if other modules need them; export `InMemoryBusinessRepo`, `InMemoryWebsiteRepo`, `InMemoryJobRepo`, `MemoryStore`, `in_memory_repositories` from `tests/fakes/__init__.py` and add them to the protocol-conformance test.
7. Docs housekeeping: list every added dependency with its licence in `docs/DEPENDENCIES.md` (typer, openpyxl, types-openpyxl and their transitive packages; sqlalchemy, asyncpg, alembic, cryptography, greenlet, mako, markupsafe, cffi, pycparser; phonenumbers, dnspython, selectolax, tldextract, idna, playwright, charset-normalizer, httpx); update spec text that drifted: `03 A1.1` radius-box golden values (edges 23765109, 90363088, 23855491, 90461912 microdegrees for centre 23.8103, 90.4125, radius 5000 m), `05 §2.1/§8.4` index expression `lower(name COLLATE "C")`, `04 §12` sub-package layout, `06 B4` proxy label format, `02` file names. The decisions log `docs/spec/_reviews/decisions-phase1.md` is the source for all of these.

Done when: `leadatlas --help` works, `leadatlas db migrate` works against the running database, `leadatlas doctor` reports Chrome, DB, migrations and DNS, and `leadatlas search` against the in-process fake Google server runs a full job (R6).

### R6. End-to-end tests with the fake Google server

Add `backend/tests/integration/e2e/`. Drive the real CLI against: real PostgreSQL, the local fake Google server (`tests/fakes/google_server.py`, which serves real fixture payloads), and a local fake website server. No real internet. Cover the Phase 1 acceptance list from `docs/spec/12-tasks.md` section 5: a full search writes CSV and XLSX; a grid search returns more unique places than a single search cap with zero duplicate `place_id`; phones are E.164 with a line type; emails carry flags and MX results and every contact has confidence and sources; kill the process mid-job and `jobs resume` finishes with no duplicates; a scripted block ends the job `partial(blocked)` with rows kept and a stated reason; the summary printed to the terminal contains only counts and paths, never scraped text. Also run the 07 §18.1 and §18.4 checks that were deferred.

### R7. First real Google run (careful, small)

Only after R6 passes. Use the owner's Mac (the IP is in Bangladesh; Google serves consent-free pages there). Budget: one Dhaka restaurant search and one small Austin search, fast mode first, `--max-results 20`, then one browser-mode run. Stop at the first block signal and report it; never retry in a loop. Record what real Google does that the fixtures did not show: consent button labels, end-of-list wording, block-page markup, the place-page state. Capture one real place-page fixture and one consent-page fixture (sanitized: no cookies, tokens, `psi`/`ech`/`sig` values) into `backend/tests/fixtures/google/`, then fix any parser or collector gap with tests. Verify strategy P (the lightweight detail preview) if it is worth enabling; otherwise leave `maps_detail_preview_enabled` off and mark it unverified. Verify that `cid` derived from `data_id` holds on more than one record. Re-check headed off-screen mode returns full data (review counts, seven-day hours). Close the ADRs (`0001`, `0003`, `0004`) with the final facts. Write measured numbers to `docs/benchmarks.md`: places per minute in fast mode, email found-rate, verified-email rate, and time for a grid city run. Targets (goals, not promises): fast mode over 50 places in under 10 seconds; a city grid run over 450 unique places in under 6 minutes.

### R8. Phase 1 acceptance and clean-up

1. All items of `docs/spec/12-tasks.md` section 5 pass.
2. Tick every acceptance criteria checklist in specs 02 to 07 with test names.
3. Open the first exported CSV in Excel or Google Sheets by hand: phone numbers must keep their `+` and leading zeros; no formula runs.
4. Remove stray docker containers, networks and volumes created by agent worktrees (names start with `agent-`); never touch the `leadatlas-db-1` container or other projects' containers.
5. Update `README.md` with a real quick start (clone, `make setup`, `docker compose up -d db`, `leadatlas db migrate`, an example search).
6. Commit with conventional messages; no remote, no push.

## 5. After Phase 1 (not started)

- **Phase 2, API and dashboard.** Spec `08-api.md` (FastAPI, cookie sessions with CSRF, SSE progress, thin routers, generated OpenAPI) then `09-frontend.md` (Next.js, generated types, plain Leaflet; `react-leaflet` is excluded for licence reasons). Needs the Phase 2 storage tables (users, sessions, audit log, exports, settings, proxies) and `UserRepo`; this also unlocks `leadatlas user create`. Add `LeadSort`, new endpoints listed in the decisions log, webhooks (needs `SafeFetcher.post` and `check_target`).
- **Phase 3, outreach.** Spec `10-outreach.md`: SMTP accounts, sandboxed templates, campaigns, suppression, unsubscribe endpoint, at-most-once sending, warm-up caps. Needs its tables and repositories in storage.
- **Phase 4, optional.** Chrome extension, AI agent skill, Google Sheets export.

## 6. Lessons that apply to every remaining task

- Green tests are not proof. Every independent review so far found real defects that tests missed: password leakage in an error message, a sandbox escape through WebSockets and redirects, a decompression bomb, a scoring step cancelled after a deadline, duplicate workers on one job. Always run an independent adversarial review and require a test that fails before each fix.
- Tests that use in-memory fakes never suspend, so they cannot reach concurrency bugs. Add at least one test per async stage whose repository really yields.
- Treat every statement about Google's behaviour as unverified until observed. Spike results beat README claims; positions in Google's data drift, so keep them in the single path table and watch the canary.
- Agents hit usage limits and get interrupted. Work in small committed steps on a branch, keep a written state of what is done, and resume from `git status` rather than starting over.
- Keep the owner informed in plain language: what is done, what is verified, what is not.

## 7. Agent brief template

```
You are implementing <task id> <title> for LeadAtlas. Project: /Users/pylot/Downloads/leadatlas.
Work in: <worktree path or branch>. Do not commit or push.
Read first: docs/HANDOFF.md, docs/spec/00, 01, 11, 12, _reviews/decisions-phase1.md, <module spec>.
Own only: <paths>. Do not edit anything else; report contract change requests instead.
Deliver: <items> with a test per item that fails before the fix.
Rules: clean room, no challenge solving, no UA spoofing, no real network in tests,
       files under ~300 lines, mypy strict, coverage gates.
Prove: make check (and make test-browser / db suite where relevant) green; paste the tails.
Hand back: files changed; acceptance items ticked with test names; deviations; gaps; contract change requests.
```
