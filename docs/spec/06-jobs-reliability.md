# 06. Jobs and reliability

Scope: `backend/src/leadatlas/jobs/` (orchestrator, task queue, worker, checkpoints, resume, progress events) and `backend/src/leadatlas/reliability/` (rate limiter, circuit breaker, proxy pool, canary, drift, health, logging). Phase 1.

This file conforms to [01-contracts.md](01-contracts.md). Text marked `(CR-n)` relied on a contract change request ([C5](#c5-contract-change-requests)); all are resolved in 01, see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md). Settings marked `(S)` are new and listed in [C6](#c6-proposed-settings). All other setting names come from 01 section 7.

Hard rules restated: on a block we back off and report; we never solve or click through a challenge; a job that stopped early is `PARTIAL` with a `stop_reason`, never `COMPLETED`. Both modules import `domain` and third-party packages only; every collaborator arrives by injection from the `bootstrap/` package. No code here calls `datetime.now()`, `asyncio.sleep()`, `asyncio.timeout()`, `time.*`, or `random.*`; the only exception is `reliability/clock.py`.

## 0. Decisions at a glance

| # | Decision |
|---|---|
| D1 | One job run = one `run_job` task executing `JobRunner.run(job_id)`. First run, crash recovery, and resume use the same code path, because every stage is idempotent and all durable state is in PostgreSQL. Nothing is checkpointed to files or memory. |
| D2 | A stop reason has a scope. `CANCELLED` and `MAX_DURATION` stop the job. `BLOCKED`, `ERROR_BUDGET`, `MAX_RESULTS`, `FORMAT_CHANGED` stop the stage where they occur; later stages still run on the data already saved (table in A4.1). The first reason raised is the job's `stop_reason`. |
| D3 | Queue: a minimal in-house Postgres table with `FOR UPDATE SKIP LOCKED` is the reference implementation. `procrastinate` may replace it only if it passes the checklist in A7.1 (ADR-0002, task S4). Both sit behind `TaskQueue` plus the jobs-internal `QueueBackend` protocol and must pass the same contract tests. |
| D4 | Progress reaches SSE by Postgres `NOTIFY` used as a wake-up signal; the job row is the source of truth. Fallback is polling the job row every 2 s. A lost notification can only delay an update. |
| D5 | Rate limiter state is process-local (single worker process). Breaker state is held in memory and written through to `breaker_state` on every change that matters after a restart. |
| D6 | The canary only alerts. It never disables a collector or blocks job creation; jobs have their own `FORMAT_CHANGED` stop. |
| D7 | `max_duration_s` is a budget per run (first run, each resume, each crash recovery), not cumulative. |
| D8 | `max_results` counts unique in-area results of the job and is exact: the job never links more than that many in-area results. |

---

# Part A — `jobs`

## A1. File layout and public exports

| File | Responsibility |
|---|---|
| `__init__.py` | Exports: `JobService`, `JobRunner`, `Deps`, `Gates`, `Worker`, `PgTaskQueue`, `PgJobSignals`, `TASK_RUN_JOB`, `TASK_RUN_EXPORT`, `TASK_RUN_CAMPAIGN`, `TASK_RUN_CANARY`, `TaskHandler`, `TaskRegistry` |
| `service.py` | `JobService`: `estimate`, `create`, `cancel`, `resume`. The only entry point for `api` and `cli` |
| `deps.py` | `Deps` (frozen dataclass of ports), `Gates` (process-global semaphores) |
| `context.py` | `RunContext`, `StopController`, `ResultBudget`, `ErrorBudget` |
| `aio.py` | `race_sleep(clock, coro, seconds)` (timeout built on `Clock`), `cancel_and_wait(tasks, clock, timeout_s)` |
| `progress.py` | `ProgressTracker` (in-memory counters, throttled flush, signal publish) |
| `runner.py` | `JobRunner.run`: stage sequencing, deadline and cancel watchers, exception boundary, finish |
| `stage_plan.py`, `stage_collect.py`, `stage_detail.py`, `stage_enrich.py`, `stage_score.py` | One stage each |
| `block_policy.py` | `guarded_call` (breaker gate, rule W waits) and the cell retry sequence of A5 |
| `ingest.py` | Place → phone, website kind, upsert, distance, `in_area`, link, budget, drift counters |
| `events.py` | `JobSignal` payload builders, `PgJobSignals` (NOTIFY publisher, LISTEN fan-out) |
| `queue.py` | `QueueBackend` protocol, `PgTaskQueue` (enqueue, claim, heartbeat, complete, fail, release, stats) |
| `tasks.py` | Task names, payload validation, `TaskRegistry`, `run_job` and `run_canary` handlers, dead-letter hooks |
| `worker.py` | `Worker`: claim loop, slots, heartbeats, signal handling, shutdown; `main()` |
| `process.py` | `serve`: the process start of `python -m leadatlas.jobs.worker` (logging, container, schema check, signals; A7.5) |
| `maintenance.py` | Startup recovery, periodic recovery, canary scheduling, purges |

Every file stays under about 300 lines. `stage_collect.py` holds only the worker loop; retry logic and ingest are separate files for that reason.

## A2. Job state machine

States are `JobStatus`. `stop_reason` is set iff status is `PARTIAL` or `CANCELLED`; `error` iff `FAILED`. Every transition is a compare-and-set, `JobRepo.transition(job_id, expected=…, to=…)` (CR-1); a `False` return means another actor won and the caller re-reads the job.

| From | To | Trigger | Actor | Side effects |
|---|---|---|---|---|
| — | `PENDING` | `POST /jobs` | `JobService.create` | `JobRepo.create`, then `enqueue(run_job)`; stage `QUEUED` |
| `PENDING` | `RUNNING` | Worker starts the task | `JobRunner.run` | `started_at` set if null |
| `PENDING` | `CANCELLED` | Cancel before start | `JobService.cancel` | `stop_reason=CANCELLED`, `finished_at`; the queued task later sees a terminal job and does nothing |
| `RUNNING` | `COMPLETED` | Finish: every cell `DONE` or `SPLIT`, no stop reason | `JobRunner` | `finished_at`, stage `DONE` |
| `RUNNING` | `PARTIAL` | Finish with a stop reason, or cells left unfinished | `JobRunner` | `stop_reason`, `finished_at`, stage `DONE` |
| `RUNNING` | `CANCELLED` | Cancel flag observed | `JobRunner` | `stop_reason=CANCELLED`; stage stays where it stopped |
| `RUNNING` | `FAILED` | Unexpected exception, `LocationNotFound`, or task attempts exhausted | `JobRunner` or dead-letter hook | `error`; stage stays where it stopped; saved rows stay |
| `RUNNING` | `RUNNING` | Worker restart or lease expiry (crash recovery) | Worker | `reset_running_cells`; task redelivered |
| `PARTIAL`, `CANCELLED`, `FAILED` | `PENDING` | `POST /jobs/{id}/resume` | `JobService.resume` | `prepare_resume` (CR-2), then `enqueue(run_job)` |

Illegal, answered with `Conflict`: cancel on a terminal job; resume on `PENDING`, `RUNNING`, or `COMPLETED`. `COMPLETED` is final.

`JobService.cancel(job_id)`: (1) load, `NotFound` if missing; (2) terminal → `Conflict`; (3) `PENDING` → try CAS to `CANCELLED`; on success publish a `status` signal and return; (4) otherwise `request_cancel(job_id)` and return the job (still `RUNNING`; the runner finishes the transition).

What resume re-does:

| Stage | On resume |
|---|---|
| Plan | Stored area reused (CR-5); `add_cells` is a no-op for existing cells |
| Collect | `DONE`, `SPLIT`, `SKIPPED` cells untouched. `BLOCKED`, `FAILED`, `RUNNING` were reset to `PENDING` and are searched with all other `PENDING` cells |
| Detail | Only businesses not yet detail-checked within `detail_recheck_ttl_s` (S) |
| Enrich | Only domains without a usable cached profile |
| Score | All in-area results are scored again (pure, cheap, upsert) |

## A3. Cell state machine

A cell row is identified by `(job_id, keyword, cell_id)`.

| From | To | Trigger |
|---|---|---|
| — | `PENDING` | `add_cells` during plan, or as a child of a split |
| `PENDING` | `RUNNING` | `claim_next_cell` (atomic in storage) |
| `RUNNING` | `DONE` | Collect returned without a block and the cell was not split (includes zero results, and saturated cells that may not split, which carry a `truncated_reason`) |
| `RUNNING` | `SPLIT` | Saturated, `planner.can_split(cell, grid)`, and the cell budget allows; 4 children added first |
| `RUNNING` | `BLOCKED` | Block signal still present after the retry sequence of A5, or a wait was refused after at least one blocked attempt |
| `RUNNING` | `FAILED` | Unexpected exception while collecting or ingesting the cell |
| `RUNNING` | `PENDING` | `reset_running_cells`: at run start, at finish (releases cells whose collect was cancelled or never attempted), and on recovery |
| `PENDING` | `SKIPPED` | `max_results` reached; done by `claim_next_cell` followed by `finish_cell(SKIPPED, found=0, new=0)` |
| `BLOCKED`, `FAILED` | `PENDING` | `prepare_resume` only |

`DONE`, `SPLIT`, `SKIPPED` are final. A cell that was never searched is never reported as `DONE`. `Progress.cells_done` counts `DONE + SPLIT`; `cells_blocked` counts `BLOCKED`.

## A4. Orchestrator

### A4.1 Runtime objects

- **`Deps`**: one frozen dataclass per process holding `clock`, `rng`, `settings`, repositories (`jobs`, `businesses`, `websites`, `scores` (`ScoreRepo`), `score_profiles` (`ScoreProfileRepo`), `health` (CR-10)), `geocoder`, `planner`, the coverage functions `distance_from_center_m` and `is_in_area` (01 §4.3), `collectors: Mapping[CollectMode, PlaceCollector]` with all three modes, `detail`, `crawler`, `verifier`, `mail_checks` (`MailCheckApplier`), `phones`, `classifier` (`WebsiteClassifier`), `scorer`, `limiter`, `breaker`, `signals` (CR-11), `browsers: Sequence[BrowserLifecycle]` (CR-12), `drift` (`DriftRecorder`, B5.5), `gates`.
- **`Gates`**: process-global `asyncio.Semaphore`s shared by all jobs and the canary: `google_search` (`google_search_concurrency`, 1), `google_detail` (`google_detail_concurrency`, 3), `sites` (`site_concurrency`, 16).
- **`RunContext`**: per run. `job`, `spec`, `area`, `deadline_at`, `stop`, `progress`, `budget`, `drift` counters, `blocked_streak`, `inflight`.
- **`StopController`**:

```python
class StopController:
    first_reason: StopReason | None                 # set once; later reasons are logged only
    def request(self, reason, *, scope: Literal["stage", "job"], hard: bool = False) -> None
    def stage_stopped(self) -> bool                 # a stage- or job-scope stop is active
    def job_stopped(self) -> bool
    def begin_stage(self) -> None                   # clears the stage flag, never the job flag
    async def sleep(self, seconds: float) -> bool   # False if any stop interrupted the sleep
```

Stop scopes and their effect on later stages:

| Reason | Scope | Raised when | In-flight work | Stages still run afterwards |
|---|---|---|---|---|
| `CANCELLED` | job, hard | Cancel flag observed | Cancelled immediately | none |
| `MAX_DURATION` | job, soft; hard after `stop_grace_s` (S, 30) | `clock.now() >= deadline_at` | May finish within the grace, then cancelled | score |
| `MAX_RESULTS` | stage (collect) | Budget is 0 and cells remain unfinished | Finishes | detail, enrich, score |
| `BLOCKED` | stage (collect or detail) | A5 | Finishes | all remaining |
| `ERROR_BUDGET` | stage | A4.11 | Finishes | all remaining |
| `FORMAT_CHANGED` | stage; also disables detail | `FormatChanged` raised, or drift trip-wire (B5.5) | Finishes | enrich, score |

Ownership of limiter and breaker calls (exactly one layer records the outcome of a request, so no failure is counted twice):

| Target | Concurrency | `breaker.allow`, `limiter.acquire`, `record_*` called by |
|---|---|---|
| `google.search` | `gates.google_search` | `jobs` (collect stage, canary) |
| `google.detail` | `gates.google_detail` | `jobs` (detail stage, canary) |
| `nominatim` | none needed (one call per job) | the `Geocoder` implementation, internally |
| `site:<domain>` | `gates.sites` limits distinct domains, held by `jobs` | the `enrich` fetch layer, internally, per request |

Order for every Google call: semaphore → `breaker.allow` → `limiter.acquire` (first request only; collectors acquire for every further page, retry or place page, 02 C5) → remote call → exactly one of `record_success` / `record_failure`, against `block.target`. If the task is cancelled between `allow` and the call, nothing is recorded (the breaker expires an unreported trial, B3.3).

### A4.2 Run entry (`JobRunner.run(job_id)`)

1. Load the job. Missing → log `job.missing`, return. Terminal status → log `job.duplicate_delivery`, return.
2. `PENDING` → CAS to `RUNNING` (CAS lost → re-read and go to 1). `RUNNING` → continue (crash recovery).
3. Bind log context `job_id`. `reset_running_cells(job_id)`.
4. Build `RunContext`: `deadline_at = clock.now() + spec.max_duration_s`; counters seeded from `JobRepo.get_counts(job_id)` (CR-4), never from the stored `Progress`; `budget.remaining = max_results - counts.results_in_area` (or `None`).
5. Start two watcher tasks: **deadline** (`clock.sleep` until `deadline_at`, then `stop.request(MAX_DURATION, scope="job")`; after `stop_grace_s` more, upgrade to hard) and **cancel** (every `cancel_poll_interval_s` (S, 1.0) call `is_cancel_requested`; when true, `stop.request(CANCELLED, scope="job", hard=True)`).
6. Run stages in order: plan, collect, detail, enrich, score. Before each: `stop.begin_stage()`, skip per the table in A4.1 and per the job spec, set `progress.stage`. Each stage runs its workers in one `asyncio.TaskGroup`. On a hard stop the runner cancels that group's tasks, awaits them with `cancel_and_wait(..., timeout_s=15)`, then calls `close_contexts()` on every `BrowserLifecycle` and logs `browser.force_closed` at warning if the count is above 0.
7. Finish (A4.8). Watchers are cancelled and awaited in a `finally`.

### A4.3 Plan (stage `PLANNING`)

1. `area = job.area` if stored; else `geocoder.resolve(spec.location)`, then `set_area(job_id, area)` (CR-5). `LocationNotFound` → job `FAILED` with `error="location_not_found: <message>"`; `GeocoderUnavailable` → `FAILED` with `error="geocoder_unavailable: <message>"` (resumable).
2. Keywords: strip, drop case-insensitive duplicates, keep order.
3. `cells = planner.initial_cells(area, spec.grid)`. For each keyword in order: `add_cells(job_id, keyword, cells)`. Storage ignores existing `(job_id, keyword, cell_id)` rows, so re-running the stage changes nothing.
4. `progress.cells_total` from `get_counts`; flush.

`GridOptions.max_cells` bounds the number of cell rows per `(job, keyword)`, initial cells plus children (CR-15a).

### A4.4 Collect (stage `COLLECTING`)

Collector: `collectors[spec.collect_mode]` (the `HYBRID` collector falls back to the browser itself, 02 §5). Start `google_search_concurrency` worker tasks. Each worker:

1. Stop if `stop.stage_stopped()`.
2. If `budget.exhausted()`: claim and finish every remaining cell as `SKIPPED`; if at least one cell was skipped, or any cell of the job is `RUNNING`, `BLOCKED`, or `FAILED`, call `stop.request(MAX_RESULTS, scope="stage")`. Exit. (Budget reached exactly when the last cell ended raises no stop reason.)
3. `is_cancel_requested` (one query per cell is cheap) → request `CANCELLED`, exit.
4. `claim_next_cell`. `None` and `inflight == 0` → exit. `None` and `inflight > 0` → wait on the `cell_finished` condition and go to 1, because a running cell may still split.
5. `inflight += 1`; bind log context `cell_id`, `keyword`, `target="google.search"`; run **process cell**; `inflight -= 1`; notify `cell_finished`.

Process cell `(keyword, cell)`:

1. `query = CellQuery(keyword, cell, language=spec.language, country_code=area.country_code or spec.country_code, max_results=budget.remaining, saturation_threshold=grid.saturation_threshold)`.
2. Run the retry sequence of A5 around `collector.collect(query)`. After every attempt, blocked or not, ingest `result.places` (A4.5) and add `result.fallback_hits` (CR-6) and `len(result.warnings)` to the drift counters.
3. Outcome **clean** (no block): `record_success`; `blocked_streak = 0`; error budget `record_ok`.
   - Truncation guard: if a budget was passed, `len(result.places) >= ` that budget, and `budget.remaining > 0` after ingest, the collector may have stopped early because of the hint. Collect the same cell once more with `max_results=None` through the same guarded path, then continue with that result. At most one re-collect per claim.
   - If `result.saturated` and `planner.can_split(cell, grid)` and `counts.cells_by_keyword[keyword] + 4 <= grid.max_cells`: `children = planner.split(cell)`; `add_cells(job_id, keyword, children)`; `finish_cell(SPLIT, found, new)`; re-read `cells_total` from `get_counts` (never increment blindly, so a replay after a crash cannot double count).
   - Else `finish_cell(DONE, found, new)`. If it was saturated but could not split, pass `truncated_reason` (`MAX_DEPTH` when `cell.depth >= grid.max_depth`, else `MIN_CELL_SIZE` when `can_split` is false, else `MAX_CELLS`), increment `progress.cells_truncated`, log `cell.saturated_unsplit` at warning and set `saturated_unsplit=true` in the `cell` event.
4. Outcome **blocked** or **refused**: per A5.
5. `FormatChanged` raised by the collector: `stop.request(FORMAT_CHANGED, scope="stage")`; `drift.record_format_changed(...)`; the cell stays `RUNNING` and is released to `PENDING` at finish. No breaker failure is recorded (it is not a block).
6. Any other exception: log `cell.failed` at error with `exc_info`; `finish_cell(FAILED, found, new)`; error budget `record_error` (A4.11).

`found` = places this claim newly linked to the job; `new` = those whose upsert created the business.

### A4.5 Ingest one place

Places are processed in the order returned. Before each place: if `budget.exhausted()`, stop and count the rest as `dropped_over_budget` (logged, not stored).

1. `phone = phones.normalize(place.phone_raw, place.address.country_code or area.country_code or spec.country_code)` when `phone_raw` is set, else `None`.
2. `kind = classifier.classify(place.website_url)`; `domain = classifier.registrable_domain(place.website_url)` when `kind == SITE`, else `None`.
3. `r = businesses.upsert(place, phone, kind, website_domain=domain)`.
4. `distance_m = distance_from_center_m(area, place.location)`.
5. `in_area = is_in_area(area, place.location, strict_clip=grid.strict_clip)` (unknown location → `True`; radius areas use `area.radius_m`).
6. `linked = jobs.link_result(job_id, r.business_id, distance_m=distance_m, in_area=in_area)`. If `linked`: `found += 1`, `progress.places_found += 1`; if `r.created`: `new += 1`, `progress.places_new += 1`; if `in_area`: `budget.take(1)`.

An exception for one place is caught, logged as `place.failed` (dedup key only, never the payload), and counted. If at least 3 places and more than half of a result fail, the cell fails (A4.4 step 6). One bad record never stops a cell.

### A4.6 Detail (stage `DETAILING`, `HYBRID` only)

1. `candidates = jobs.list_detail_candidates(job_id, required={"phone_raw","website_url","hours"}, recheck_after_s=detail_recheck_ttl_s)` (CR-9): in-area results with at least one required field `None` and no detail check within the TTL, ordered by `distance_m` ascending (nulls last), then `business_id`. `details_total = len(candidates)`, `details_done = 0`.
2. Start `google_detail_concurrency` workers over the list. Per item: stop check → `needed` = required fields that are `None` → guarded call (A5, detail variant) of `detail.enrich(place, needed)` under `gates.google_detail` and target `google.detail`.
3. Clean: `record_success`; if `result.filled` is non-empty, normalise phone and classify website again and `upsert` the merged place (storage keeps existing non-null values); always `mark_detail_checked(business_id, clock.now())` (CR-9); `details_done += 1`.
4. Blocked: `record_failure`; the item is not marked, so a resume retries it; see A5.3 for the stop rule.
5. Exception for one item: logged, error budget, item not marked.

### A4.7 Enrich (stage `ENRICHING`, skipped when `EnrichMode.OFF`)

1. Build the domain map from `businesses.stream(LeadFilter(job_id=…, in_area=True, website_kind={SITE}, sort=LeadSort.DISTANCE))` (CR-14): `domain = classifier.registrable_domain(website_url)`; the first business seen per domain (nearest first) supplies `start_url` and `ListingHints(name, phone_e164, category, country_code)`. `websites_total = len(map)`.
2. One task per domain, bounded by `gates.sites`. Per domain:
   1. Stop check.
   2. `cached = websites.get_fresh(domain, website_cache_ttl_s)` (storage applies `website_failure_ttl_s` to non-conclusive profiles, 01 §4.6). Usable if not `None`, `mismatch` is false, and `cached.enrich_mode` is at least `spec.enrich_mode` (CR-15d). A usable profile is not crawled again.
   3. Otherwise `profile = crawler.crawl(start_url, hints, spec.enrich_mode)`. Remote failures arrive as data in `fetch_status`; they never stop the job and never touch a Google breaker.
   4. If `spec.verify_emails`: for each distinct domain of the profile's `EMAIL` contacts lacking both `MX_OK` and `MX_FAIL`, call `verifier.check_mail_domain(domain)` through a per-run memo (`dict[str, asyncio.Task]`), so each mail domain is checked once per run. Apply with `mail_checks.apply(profile, checks)` (04 §11.3 owns the flag and `email_host` rules; a failed check sets no flag).
   5. If `spec.detect_tech` is false: `profile = profile.model_copy(update={"tech": None})` (CR-15c; storage keeps any earlier tech snapshot).
   6. `websites.save(profile)` once, only if it was crawled or its flags changed. `websites_done += 1`.
3. Exception for one domain: logged as `site.failed`, error budget, nothing saved for it.

### A4.8 Score and finish

Score (stage `SCORING`): `scorer = deps.scorer.with_custom(await score_profiles.list())`; stream `LeadFilter(job_id=…, in_area=True)`, call `scorer.score(lead, spec.score_profile)`, persist with `scores.save_many(batch)` (`ScoreRepo`; CR-8 rejected) in batches of 200, yielding with `clock.sleep(0)` between batches. Runs after every stop reason except `CANCELLED`.

Finish:

1. `drift.record_job(job_id, counters)` (B5.5). Flush progress.
2. `reset_running_cells(job_id)`; `counts = get_counts(job_id)`.
3. Decide the status:

| Condition, first match wins | Status |
|---|---|
| `stop.first_reason == CANCELLED` | `CANCELLED`, `stop_reason=CANCELLED` |
| `stop.first_reason` is set | `PARTIAL` with that reason |
| Any cell `BLOCKED` | `PARTIAL(BLOCKED)` |
| Any cell `FAILED` | `PARTIAL(ERROR_BUDGET)` |
| Any cell `PENDING` or `RUNNING` | `FAILED`, `error="invariant: unfinished cells without stop reason"` |
| Otherwise (all cells `DONE` or `SPLIT`) | `COMPLETED` |

4. Stage `DONE` for `COMPLETED` and `PARTIAL`. CAS `RUNNING` → final status. Publish the `status` signal. Log `job.finished` with status, reason, counts, and duration.

### A4.9 Progress writes

`ProgressTracker` owns the mutable counters. Any change marks it dirty. Flush rule, at most one `update_progress` per job per `progress_min_interval_s` (S, 1.0):

1. On a change: if `now - last_flush >= 1.0`, flush now. Otherwise, if no trailing flush is scheduled, schedule one at `last_flush + 1.0`.
2. A forced flush (stage change, finish, shutdown) waits for the remaining interval, then writes. It is never skipped and never breaks the limit.
3. A flush sets `updated_at = clock.now()`, calls `update_progress`, then publishes a `progress` signal. A failed publish is logged at warning and ignored.

`finish_cell`, `link_result`, and other row writes are not progress writes and are not throttled. After a restart, `cells_*` and `places_*` are rebuilt from `get_counts`; `details_*` and `websites_*` restart at the size of the remaining work.

### A4.10 Deadline, `max_results`, cancellation

- **Deadline.** Soft stop at `deadline_at`: no new cell, detail call, or site starts; every `stop.sleep` (retry and cooldown waits) returns at once. In-flight units get `stop_grace_s`; then the stage group is cancelled as in A4.2 step 6. Result: `PARTIAL(MAX_DURATION)`. Scoring still runs.
- **`max_results`.** Counted in `ResultBudget` as unique in-area results. Enforced in three places: the per-cell hint, the per-place check in ingest, and the per-loop check in collect. Later stages run in full.
- **Cancellation.** Latency target: status `CANCELLED` within 5 s of the request in normal conditions. On observation: stage tasks are cancelled and awaited; collectors and renderers close their browser contexts in their own `finally` blocks; the runner then calls `close_contexts()` as a backstop. Cells whose collect was cancelled return to `PENDING`. Rows already saved stay. No scoring.
- **Worker shutdown is not cancellation.** `CancelledError` arriving from outside (the worker cancels the runner task) is handled in A7.5: the job stays `RUNNING`.

### A4.11 Error budget and exception boundaries

`ErrorBudget`, one instance per stage per run: `record_ok()` resets the consecutive count; `record_error()` adds to consecutive and total. Exceeded when consecutive ≥ `error_budget_consecutive` (S, 3) or total ≥ `error_budget_total` (S, 10) → `stop.request(ERROR_BUDGET, scope="stage")`. Only unexpected exceptions count. Blocks, timeouts, and remote failures are data and never count.

| Boundary | Catches | Result |
|---|---|---|
| One place (ingest) | `Exception` | Log `place.failed`, count; cell continues |
| One cell | `FormatChanged` | Stage stop `FORMAT_CHANGED` |
| One cell | other `Exception` | Cell `FAILED`, error budget |
| One detail item, one site | `Exception` | Logged, error budget, item left for resume |
| `JobRunner.run` | `LocationNotFound` | Job `FAILED` |
| `JobRunner.run` | other `Exception` | Best effort: flush progress, `reset_running_cells`, close contexts, CAS to `FAILED` with `error="<ExceptionType>: <message, 300 chars max, redacted>"`. If that cleanup itself raises, the original exception propagates and the queue retries the task |
| `JobRunner.run` | `CancelledError` from outside | Cleanup of A7.5, then re-raise |
| Worker, around a handler | `Exception` | `queue.fail(task)` with backoff |

Rules: no bare `except`; `CancelledError` is always re-raised after cleanup; every `except Exception` logs with `exc_info=True` and increments a named counter that appears in `job.finished`. Nothing is swallowed silently.

## A5. Block retry policy

Inputs: `block_retry_waits_s = (30, 90)`, `block_max_cells_before_stop = 3`, `block_max_wait_s` (S, 600), and the breaker's `retry_after_s`.

**Rule W (wait or stop).** A wait of `w` seconds for Google is taken only if `w <= block_max_wait_s` and `clock.now() + w < deadline_at`. Otherwise the wait is refused. All waits use `stop.sleep`, so cancel and deadline interrupt them.

### A5.1 Guarded call

1. `d = breaker.allow(target)`.
2. If `d.allowed`: `limiter.acquire(target)`, run the call inside the semaphore, return its result.
3. If not allowed: publish a `block` event with `retry_after_s`. If rule W refuses `d.retry_after_s`, return `REFUSED`. Otherwise `stop.sleep(d.retry_after_s)`; if interrupted return `STOPPED`; else go to 1.

### A5.2 Cell sequence (collect)

For `attempt` in 0, 1, 2 (one initial try plus one retry per entry of `block_retry_waits_s`):

1. Guarded call of `collect`. `STOPPED` → leave the cell `RUNNING` (released later), return. `REFUSED` → if this cell already had a blocked attempt mark it `BLOCKED`, else leave it `RUNNING`; `stop.request(BLOCKED, scope="stage")`; return.
2. Ingest the places. No block → clean outcome (A4.4 step 3), return.
3. Block: `breaker.record_failure(target, cause_from_block(block.kind))` (mapping in B3.1); `health.add_block_event(...)`; log `block.detected` at warning.
4. If `attempt == 2`: `finish_cell(BLOCKED)`; `blocked_streak += 1`; if `blocked_streak >= block_max_cells_before_stop`, `stop.request(BLOCKED, scope="stage")`. Return.
5. `w = block_retry_waits_s[attempt]`. Rule W refuses → `finish_cell(BLOCKED)`, `stop.request(BLOCKED, scope="stage")`, return. Else `stop.sleep(w)` and loop. The next guarded call then waits out whatever remains of the breaker cooldown, so the effective pause is `max(w, cooldown remaining)`.

`blocked_streak` counts cells that ended `BLOCKED` with no `DONE` or `SPLIT` cell in between. It is one counter per run, shared by all collect workers (single event loop, no `await` between read and write).

The job **waits** while each single wait fits rule W. It **ends `PARTIAL(BLOCKED)`** when (a) 3 consecutive cells ended `BLOCKED`, or (b) a required wait exceeds `block_max_wait_s` or the deadline. Places returned together with a block are always kept.

Worked example, CAPTCHA on every request (threshold 2, cooldown 300 s, trials 2):

| t (s) | Event | Breaker afterwards |
|---|---|---|
| 0 | Cell A try 1 blocked | `CLOSED`, 1 failure. Wait 30 |
| 30 | Cell A try 2 blocked | `OPEN` until 330. Wait 90, then cooldown remainder 210 |
| 330 | Cell A try 3 (half-open trial) blocked → A `BLOCKED`, streak 1 | `OPEN` ×2 until 930 |
| 330 | Cell B claimed; breaker denies, `retry_after_s=600` ≤ 600 → wait | |
| 930 | Cell B try 1 (trial) blocked. Wait 30 | `OPEN` ×4 until 2130 |
| 960 | Breaker denies, `retry_after_s=1170` > 600 → refused → B `BLOCKED`, job `PARTIAL(BLOCKED)` | |

Four requests in 16 minutes, then an honest stop. With HTTP 429 (cooldown 60 s) the same rules give six requests and a stop at t = 960 s, with cell C never attempted and left `PENDING`.

### A5.3 Detail variant

No per-item waits (they would multiply by the number of leads). An item that returns a block is skipped and left unchecked. `detail_block_streak` counts consecutive blocked items; at `block_max_cells_before_stop` the stage stops with `BLOCKED`. Between items the breaker (threshold 2) opens and the guarded call waits or refuses under rule W exactly as above. A refusal stops the stage with `BLOCKED`. Enrich and score still run.

### A5.4 Blocked cells and resume

`prepare_resume` turns `BLOCKED` cells back into `PENDING`. The resumed run starts with the persisted breaker state: if `google.search` is still `OPEN` with `retry_after_s > block_max_wait_s`, the collect stage ends `BLOCKED` again without sending a request, and the cells stay `PENDING`. Resuming early therefore cannot extend a block.

## A6. Checkpoint and resume

Durable state, all in PostgreSQL: the job row (status, stop reason, cancel flag, area, progress), `job_cell` rows, `business` / `job_result` / `website` / `contact` / `lead_score` rows, `task_queue`, `breaker_state`. Checkpoints are implicit: a cell is checkpointed when `finish_cell` commits; a place when `link_result` commits.

Idempotency of each stage (re-running must not duplicate rows):

| Stage | Why a re-run is safe |
|---|---|
| Plan | `add_cells` ignores existing `(job_id, keyword, cell_id)`; cell ids are deterministic; the area is stored once |
| Collect | `upsert` dedups on `PlaceIds.dedup_key()`; `link_result` is unique on `(job_id, business_id)` and returns `False` on replay, so counters are not inflated; children are added before the parent becomes `SPLIT`, so a crash in between replays the parent and re-adds nothing |
| Detail | `mark_detail_checked` removes the item from the candidate query; `upsert` merges and never overwrites a value with null |
| Enrich | One profile per domain (`save` upserts); usable cached profiles are skipped |
| Score | `ScoreRepo.save_many` upserts on `(business_id, profile)` |
| Finish | Status CAS from `RUNNING` only |

**Recovery at worker start** (`maintenance.recover_on_start`):

1. If `queue_single_worker` (S, true): `queue.release_orphans(worker_id)` returns every `running` task not owned by this process to `ready` at once. With several workers this step is off and lease expiry does the same within `queue_visibility_timeout_s`.
2. For each job from `list_unfinished()` (statuses `PENDING` and `RUNNING`, CR-3): if `RUNNING`, `reset_running_cells(job.id)` and log `job.recovered` with the count; if no live task exists for `run_job:<job_id>` (`queue.has_live`), enqueue one.
3. The same step 2 runs every 60 s in the maintenance loop, for `RUNNING` jobs and for `PENDING` jobs older than 30 s. This repairs a job row whose enqueue was lost.

**`POST /jobs/{id}/resume`** (`JobService.resume`):

1. Load; `NotFound` if missing. `PENDING` or `RUNNING` → `Conflict("job is already active")`. `COMPLETED` → `Conflict("job is complete")`.
2. `prepare_resume(job_id)` (CR-2), one transaction, guarded on status in {`PARTIAL`, `CANCELLED`, `FAILED`}: status → `PENDING`; `stop_reason`, `error`, `finished_at` → null; cancel flag cleared; cells `BLOCKED`, `FAILED`, `RUNNING` → `PENDING`; `progress.stage` → `QUEUED`. Returns `False` if the guard failed → `Conflict`.
3. `enqueue("run_job", {"job_id": …}, dedup_key="run_job:<job_id>")`. If this raises `QueueError`, the job stays `PENDING` and the maintenance loop enqueues it within 60 s; the API still returns success.
4. Publish a `status` signal; return the job.

Resume on `PARTIAL(MAX_RESULTS)` is allowed: collect stops again at once (budget is 0, `SKIPPED` cells stay), and detail, enrich, and score pick up anything they missed.

## A7. Task queue and worker

### A7.1 Library decision (ADR-0002, task S4)

Adopt `procrastinate` only if the S4 spike shows **all** of the following. Otherwise ship the in-house table. This spec describes the in-house semantics; they are the contract either adapter must meet.

| # | Criterion | Pass condition |
|---|---|---|
| 1 | Runtime | Current release installs and runs its own test suite on Python 3.13 and 3.14 |
| 2 | Dedup | Enqueue with a key that is already waiting is a no-op; two tasks with one key never run at the same time |
| 3 | Crash recovery | A task whose worker got `SIGKILL` is redelivered within 150 s with no manual step, and the attempt number is visible to the handler |
| 4 | Shutdown | `SIGTERM` delivers `CancelledError` to handler coroutines and re-queues the task without consuming an attempt |
| 5 | Schema | Its DDL can live in an Alembic revision owned by `storage/migrations` and upgrades deterministically |
| 6 | Driver | Works on the driver chosen in 05, or adds at most one extra pool of ≤ 5 connections |
| 7 | Tests | The queue contract tests (C2, group Q) pass on its in-memory connector with no Postgres |

Reasons the in-house table is the default: four task types, one worker, lease semantics that must match A6 exactly, an injected `Clock`, one schema tool, one driver, about 250 lines.

### A7.2 Interfaces

`TaskQueue` (01) is what `api`, `cli`, and services see. The worker uses a wider jobs-internal protocol; `PgTaskQueue` (or a procrastinate adapter) implements both.

```python
class ClaimedTask:  id: int; task: str; payload: Mapping[str, JsonValue]; attempt: int; dedup_key: str | None
class QueueBackend(Protocol):
    async def enqueue(self, task, payload, *, dedup_key: str | None = None) -> None
    async def claim(self, tasks: Sequence[str], worker_id: str) -> ClaimedTask | None
    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool  # False = lost
    async def complete(self, task_id: int, worker_id: str, *, attempt: int) -> None
    async def fail(self, task_id: int, worker_id: str, error: str, *, attempt: int,
                   retry: bool = True) -> None                           # retry with backoff, or dead
    async def release(self, task_id: int, worker_id: str, *, attempt: int) -> None  # attempt not counted
    async def release_orphans(self, worker_id: str) -> int
    async def has_live(self, dedup_key: str) -> bool                     # ready, or running with a valid lease
    async def stats(self) -> QueueStats                                  # CR-13
    async def purge_done(self, older_than: datetime) -> int
TaskHandler = Callable[[Mapping[str, JsonValue], ClaimedTask], Awaitable[None]]
```

### A7.3 Tasks

| Task | Payload | `dedup_key` | Max attempts | Slot class | Handler owner |
|---|---|---|---|---|---|
| `run_job` | `{"job_id": "<uuid>"}` | `run_job:<job_id>` | 3 | `job` | `jobs` |
| `run_export` | `{"export_id": "<uuid>"}` | `run_export:<export_id>` | 3 | `aux` | `export` (07) |
| `run_campaign` | `{"campaign_id": "<uuid>"}` | `run_campaign:<campaign_id>` | 5 | `aux` | `outreach` (10) |
| `run_canary` | `{"mode": "fast" or "browser"}` | `run_canary:<mode>` | 1 | `aux` | `jobs` → `reliability.CanaryRunner` |

Handlers are registered in `TaskRegistry` by the `bootstrap/` package. An unknown task name or an invalid payload fails the task without retry (`dead`, logged at error).

**Delivery is at-least-once.** The idempotency rule: a payload carries only the id of a durable entity; the handler loads that entity, acts according to its current state, and returns without effect if the state shows the work is done. `run_job` on a terminal job is a no-op. `run_canary` is a no-op if a run of that mode started less than 60 s ago. 07 and 10 must state the same for their handlers.

Dead-letter hooks: when `run_job` exhausts its attempts, the hook runs `reset_running_cells` and CAS `RUNNING` → `FAILED` with `error="worker_crashed: 3 attempts"`. The job can still be resumed.

### A7.4 In-house queue semantics

Table `task_queue` (DDL in C1). Status values: `ready`, `running`, `done`, `dead`. All timestamps passed to SQL come from `Clock`, never from `now()` in SQL.

- **Enqueue.** `INSERT … ON CONFLICT (dedup_key) WHERE status = 'ready' DO NOTHING`. A duplicate of a waiting task is a no-op. A duplicate of a *running* task is inserted and waits (this is what makes "resume while the previous run is still finishing" safe).
- **Claim.** One statement: select the oldest row (`ORDER BY run_at, id`) whose task is in the requested set and which is `ready` with `run_at <= now`, or `running` with `locked_until < now`, and for which no other row with the same `dedup_key` holds a valid lease; `FOR UPDATE SKIP LOCKED LIMIT 1`; set `running`, `attempts + 1`, `locked_by`, `locked_until = now + queue_visibility_timeout_s` (S, 120). A partial unique index on `dedup_key WHERE status = 'running'` makes a concurrent double claim fail; the loser treats the violation as "nothing claimed". If the claimed row has `attempts > max_attempts`, mark it `dead`, run the dead-letter hook, claim again.
- **Heartbeat.** Every `queue_heartbeat_interval_s` (S, 30) per running task: extend `locked_until`, guarded on `locked_by`, `attempts` and `status = 'running'`. If it returns `False`, or fails for longer than half the visibility timeout, the lease is lost: the worker cancels the handler so two runners never work on one job.
- **Complete.** `done`, `finished_at`.
- **Fail.** `attempts < max_attempts` → `ready` with `run_at = now + min(600, 30 · 2^(attempts-1))` and `last_error` (redacted, 500 chars); else `dead` plus hook.
- **Release.** `ready`, `attempts - 1`, `run_at = now`. If that hits the ready-key unique index (a duplicate is already waiting), mark this row `done` instead.
- **Purge.** `done` rows older than `queue_done_retention_s` (S, 604 800) are deleted by the maintenance loop. `dead` rows are kept for 30 days.

### A7.5 Worker process

Started as `python -m leadatlas.jobs.worker` (the CLI wraps it, 07). `worker_id = "<hostname>:<pid>:<start epoch>"`.

1. Configure logging, build the container, run `recover_on_start` (A6).
2. **Claim loop**, every `queue_poll_interval_s` (S, 1.0): for each slot class with a free slot, claim one task and start its handler as an asyncio task with a heartbeat task beside it. Slots: `job` = `job_concurrency` (S, 1) for `run_job`; `aux` = `aux_task_concurrency` (S, 2) for the other three. Jobs therefore run one at a time by default, while exports and campaigns are not starved by a long job.
3. **Maintenance loop**, every 60 s: worker heartbeat row (also every 30 s on its own timer), periodic recovery (A6), canary scheduling (B5.2), queue purge, breaker sweep (B3.4), export file cleanup (`export.service.cleanup_files`, 07 §6.3, 07-CR7).
4. Handler returned → `complete`. Handler raised → `fail`.

`job_concurrency > 1` is safe for Google because gates, limiter, and breaker are process-global; it only shares the same request budget between jobs.

**Graceful shutdown** on `SIGTERM` or `SIGINT` (`loop.add_signal_handler`):

1. Stop claiming.
2. Cancel every handler task. `JobRunner.run` on outside cancellation: cancel and await its stage tasks, close browser contexts, forced progress flush, `reset_running_cells`, leave the job `RUNNING`, re-raise.
3. Wait up to `shutdown_grace_s` (S, 25) for handlers to end; `release` each task (no attempt consumed). A handler that does not end in time is abandoned; its lease expires and the task is redelivered with the attempt counted.
4. Close the container (browsers, HTTP clients, database). Exit 0. A second signal exits immediately.

`docker-compose.yml` must set `stop_grace_period: 30s` for the worker service; Docker's default of 10 s is shorter than the grace.

## A8. Progress events

**Mechanism.** `JobSignals` (CR-11) with implementation `PgJobSignals`:

- `publish(signal)` runs `SELECT pg_notify('leadatlas_job', <json>)`. The JSON is `{"j": "<job_id>", "t": "<type>", "d": {…}}`, at most 512 bytes; if larger, `d` is dropped. Types: `progress`, `cell`, `block`, `status`.
- `subscribe(job_id)` yields signals for that job. The API process holds **one** dedicated listener connection (outside the pool) and fans out to one bounded queue (64) per subscriber. On overflow the oldest entries are dropped and the subscriber is told to resync.
- The listener reconnects with backoff 1, 2, 4, … 30 s.

**SSE endpoint behaviour** (route defined in 08, behaviour normative here):

1. On connect emit `snapshot`.
2. Loop: wait for a signal, or a timeout of `sse_poll_interval_s` (S, 2.0) while the listener is down, or 15 s while it is healthy.
3. On `progress`, `status`, resync, or timeout: read the job row. If `progress.updated_at` or `status` changed since the last emit, emit `progress`. If the status is terminal, emit `done` and close.
4. On `cell` or `block`: forward as received.
5. Every `sse_heartbeat_s` (S, 15) without output, send the comment line `: ping`.

Because step 3 always reads the row, the fallback (polling) and the main path produce identical `progress` and `done` events. `cell` and `block` are best-effort; clients refetch `GET /jobs/{id}/cells` when they need certainty. Reconnecting clients always get a fresh `snapshot`, so no replay log is kept. The SSE `id` is `progress.updated_at` in epoch milliseconds.

| SSE event | Data (JSON) | Sent when |
|---|---|---|
| `snapshot` | `{"job": Job}` | On connect and on resync |
| `progress` | `{"status": JobStatus, "progress": Progress}` | At most once per second per job |
| `cell` | `{"cell_id": str, "keyword": str, "status": CellStatus, "found": int, "new": int, "depth": int, "saturated_unsplit": bool}` | After each `finish_cell` |
| `block` | `{"target": str, "kind": BlockKind or null, "retry_after_s": float or null, "waiting": bool}` | On a block signal and when a wait starts or is refused |
| `done` | `{"status": JobStatus, "stop_reason": StopReason or null, "error": str or null}` | Terminal status; the stream then closes |

## A9. Composition (`bootstrap/`)

`build_container(settings, role)` with `role` in `worker`, `api`, `cli` returns a `Container` with `deps`, `queue`, `registry`, `job_service`, `health_service`, and `async aclose()`.

| Port | Implementation | Built for |
|---|---|---|
| `Clock`, `Rng` | `reliability.SystemClock`, `reliability.SystemRng` | all |
| `RateLimiter` | `reliability.LocalRateLimiter` | worker, cli; api (only `nominatim`) |
| `CircuitBreaker` | `reliability.PersistentCircuitBreaker` over `HealthRepo` | worker, cli; api |
| `ProxyPool` | `reliability.RoundRobinProxyPool` | worker, cli |
| `TaskQueue` / `QueueBackend` | `jobs.PgTaskQueue` (or the procrastinate adapter) | all |
| `JobSignals` | `jobs.PgJobSignals` | all (api subscribes, worker publishes) |
| `JobRepo`, `BusinessRepo`, `WebsiteRepo`, `ScoreRepo`, `ScoreProfileRepo`, `GeocodeCache`, `HealthRepo`, `ExportRepo`, `MaintenanceRepo` | `storage` repositories (05) | all |
| `Geocoder`, `GridPlanner`, `haversine_m` | `coverage` (03) | all |
| `PlaceCollector` ×2, `DetailEnricher`, `PlaceParser`, `BrowserLifecycle` | `maps` (02) | worker, cli |
| `SiteCrawler`, `SafeFetcher`, `PageRenderer`, `DomainVerifier`, `MailCheckApplier`, `PhoneNormalizer`, `WebsiteClassifier`, `BrowserLifecycle` | `enrich` (04) | worker, cli |
| `Scorer` | `scoring` (03) | worker, cli |
| `Exporter` and its task handler | `export` (07) | worker, cli |
| Campaign task handler | `outreach` (10) | worker |
| `DriftRecorder`, `CanaryRunner`, `HealthService` | `reliability` | worker; api (`HealthService` only) |

Rules: the API process never drives a browser and never calls Google. A `cli` container exposes `JobRunner` and the worker-alive check (`HealthRepo.last_worker_seen()` younger than 120 s, 07-CR7); the CLI may run a job in-process by calling `JobRunner.run` directly with the same container.

**Tests** never call `build_container`. They build `Deps` from `tests/fakes/`: `FakeClock`, `FakeRng`, in-memory repositories, `InMemoryQueue`, `InMemorySignals`, `ScriptedCollector`, `ScriptedDetailEnricher`, `FakeCrawler`, `FakeVerifier`, `FakeGeocoder`, `FakePlanner`, `FakeScorer`, `FakeBrowsers`. A helper `make_deps(**overrides)` returns a fully faked `Deps` so each test replaces only what it studies. Requirements on the fakes are in C2.

---

# Part B — `reliability`

## B1. File layout and public exports

| File | Responsibility |
|---|---|
| `__init__.py` | Exports: `SystemClock`, `SystemRng`, `LocalRateLimiter`, `TargetLimit`, `PersistentCircuitBreaker`, `BreakerPolicy`, `cause_from_block`, `RoundRobinProxyPool`, `parse_proxies`, `to_playwright_proxy`, `to_httpx_proxy`, `CanaryRunner`, `CanaryScheduler`, `DriftCounter`, `DriftRecorder`, `HealthService`, `configure_logging` |
| `clock.py` | `SystemClock`, `SystemRng`. The only file allowed to touch `datetime.now`, `asyncio.sleep`, `random` |
| `limits.py` | `TargetLimit`, `limits_from_settings`, target → limit lookup |
| `rate_limiter.py` | `LocalRateLimiter`, `TokenBucket` |
| `breaker_policy.py` | Pure: `BreakerPolicy` (thresholds, cooldowns), `cause_from_block`, `step(record, event, now, policy) -> (record, decision)` |
| `breaker.py` | `PersistentCircuitBreaker`: per-target locks, in-memory records, write-through, sweep |
| `proxy.py` | Parsing, validation, masking, `RoundRobinProxyPool`, adapters for Playwright and httpx |
| `canary_rules.py` | Pure: `evaluate(result, thresholds) -> CanaryVerdict`, fill-rate and fallback-ratio maths |
| `canary.py` | `CanaryRunner.run(mode)`, `CanaryScheduler.due(now)` |
| `drift.py` | `DriftCounter`, `DriftRecorder`, trip-wire, parser level |
| `health.py` | `HealthService.snapshot()` and its models |
| `logging.py` | `configure_logging`, redaction processors |

## B2. RateLimiter

`TargetLimit(min_interval_s, jitter_low_s, jitter_high_s, bucket_capacity: int | None, bucket_refill_per_s: float | None)`. The gap after each grant is `min_interval_s + rng.uniform(jitter_low_s, jitter_high_s)`, floored at 0.

| Target key | Lookup | `min_interval_s` | Jitter (s) | Bucket |
|---|---|---|---|---|
| `google.search` | exact | `google_search_min_interval_s` 2.0 | −0.5 … +0.5 | from `rate_buckets` (S), default none |
| `google.detail` | exact | 0 | +0.050 … +0.150 (`google_detail_jitter_ms`) | none |
| `nominatim` | exact | `nominatim_min_interval_s` 1.0 × process share | 0 … +0.1 (never below policy) | none |
| `site:<domain>` | prefix `site:`; one state per full key | `site_min_interval_s` 1.0 | 0 … +0.3 | from `rate_buckets["site"]`, default none |

Lookup order: exact key, then the prefix class. An unknown target raises `InvalidInput` (programmer error).

`acquire(target)`:

1. Get or create the target state: `next_allowed_at`, an `asyncio.Lock`, an optional `TokenBucket`.
2. `async with state.lock` (asyncio locks wake waiters first-in first-out, which gives fairness per target; different targets never wait for each other).
3. `wait = max(0, next_allowed_at - now, bucket.time_until_token(now))`; if positive, `clock.sleep(wait)`.
4. Take a bucket token if a bucket exists; set `next_allowed_at = clock.now() + gap`. Return.

Cancellation while sleeping releases the lock and leaves `next_allowed_at` unchanged, so a cancelled waiter consumes no slot. `TokenBucket` refills continuously (`tokens = min(capacity, tokens + elapsed · refill_per_s)`). `site:*` states are evicted when more than 2 000 exist: only states whose lock is free and whose `next_allowed_at` is in the past.

**Single-process assumption.** State is process-local. It is correct because exactly one worker process talks to Google and to websites. `nominatim` is reachable from two processes (worker, and API for `POST /jobs/estimate`), so each uses `min_interval × 2` (the "process share"), which keeps the sum within the usage policy. **Rule for multi-process later:** before a second worker is allowed, replace the implementation behind the same port with a Postgres slot reservation (`rate_slot(target, next_allowed_at)`, one atomic `INSERT … ON CONFLICT DO UPDATE SET next_allowed_at = GREATEST(next_allowed_at, :now) + :gap RETURNING` the reserved time, then sleep until it) and set `queue_single_worker=false`.

## B3. CircuitBreaker

### B3.1 Policy

| Target class | Threshold (consecutive failures) |
|---|---|
| `google.search`, `google.detail` | `breaker_google_threshold` = 2 |
| `site:*`, `nominatim` | `breaker_site_threshold` = 5 |

Cooldown = `breaker_cooldown_s[cause] × multiplier`; base values from 01 section 7 (captcha 300, unusual_traffic 300, http_403 120, http_429 60, http_5xx 30, bot_wall 300, timeout 15, connection 20, empty_html 30, other 180). The multiplier starts at 1, doubles on each re-open from `HALF_OPEN`, caps at 16, and returns to 1 when the breaker closes.

`cause_from_block(kind)`: same-named members map one to one; `CONSENT_WALL` → `OTHER`; `EMPTY_ANOMALY` → `EMPTY_HTML`.

Record per target (`BreakerRecord`, CR-10): `target`, `state`, `consecutive_failures`, `multiplier`, `last_cause`, `opened_at`, `open_until`, `trials_started`, `trials_succeeded`, `last_trial_at`, `updated_at`.

### B3.2 Transition table

`T` = `breaker_half_open_trials` (2).

| # | State | Event | Guard | Next | Effect and decision |
|---|---|---|---|---|---|
| 1 | `CLOSED` | allow | — | `CLOSED` | allowed |
| 2 | `CLOSED` | success | — | `CLOSED` | `consecutive_failures = 0` |
| 3 | `CLOSED` | failure | count + 1 < threshold | `CLOSED` | count += 1, `last_cause` |
| 4 | `CLOSED` | failure | count + 1 ≥ threshold | `OPEN` | `open_until = now + cooldown[cause] × multiplier` |
| 5 | `OPEN` | allow | `now < open_until` | `OPEN` | denied, `retry_after_s = open_until - now` |
| 6 | `OPEN` | allow | `now ≥ open_until` | `HALF_OPEN` | `trials_started = 1`, `trials_succeeded = 0`, `last_trial_at = now`; allowed |
| 7 | `OPEN` | success or failure | — | `OPEN` | ignored (late report of a request sent before opening) |
| 8 | `HALF_OPEN` | allow | `trials_started < T` | `HALF_OPEN` | `trials_started += 1`, `last_trial_at = now`; allowed |
| 9 | `HALF_OPEN` | allow | `trials_started ≥ T`, lease valid | `HALF_OPEN` | denied, `retry_after_s = breaker_half_open_retry_s` (S, 5) |
| 10 | `HALF_OPEN` | allow | `trials_started ≥ T`, `now - last_trial_at > breaker_trial_timeout_s` (S, 120) | `HALF_OPEN` | unreported trials are forgotten: `trials_started = trials_succeeded + 1`; allowed |
| 11 | `HALF_OPEN` | success | `trials_succeeded < trials_started`, `trials_succeeded + 1 < T` | `HALF_OPEN` | `trials_succeeded += 1` |
| 12 | `HALF_OPEN` | success | as 11, `trials_succeeded + 1 ≥ T` | `CLOSED` | count = 0, multiplier = 1, trial fields cleared |
| 13 | `HALF_OPEN` | success | no trial outstanding | `HALF_OPEN` | ignored |
| 14 | `HALF_OPEN` | failure | — | `OPEN` | `multiplier = min(multiplier × 2, 16)`; `open_until = now + cooldown[cause] × multiplier` (the cause of this failure decides) |
| 15 | any | sweep | `now - max(updated_at, open_until) > breaker_entry_ttl_s` (S, 3 600) | row deleted | A later call starts from a fresh `CLOSED` record |

A trial succeeds only by an explicit `record_success`; it fails by `record_failure` (any cause) and is forgotten after the lease. `retry_after_s` is `None` when allowed.

### B3.3 Serialisation and persistence

- One `asyncio.Lock` per target. `allow`, `record_success`, `record_failure` each take the lock, run the pure `step`, persist if needed, then release. There is no read-modify-write outside the lock, and rows 7 and 13 guarantee that several concurrent failures of one incident advance the state once.
- The record is loaded from `HealthRepo.load_breaker(target)` on first touch and kept in memory (single worker process, D5). `save_breaker` is awaited inside the lock for rows 3, 4, 6, 8, 10, 11, 12, 14, and for row 2 only when the count was non-zero. Rows 1, 5, 7, 9, 13 write nothing. A healthy target therefore costs no database round trip.
- After a restart the first touch loads the stored record, so an `OPEN` breaker keeps its `open_until` and multiplier. If `save_breaker` fails, the in-memory change stands, the error is logged, and the next change retries the write.
- Multi-process later: switch to `SELECT … FOR UPDATE` on every call behind the same port.

### B3.4 Sweep

The maintenance loop calls `breaker.sweep()` every 60 s: apply row 15 in memory and `HealthRepo.delete_breakers_idle_since(now - ttl)`. At most 1 000 `site:*` records are kept in memory; the least recently updated `CLOSED` ones are dropped first.

### B3.5 Worked timelines

**T1, Google CAPTCHA that clears.** t=0 failure (row 3, count 1). t=30 failure (row 4) → `OPEN` until 330. t=100 allow → denied, 230 (row 5). t=330 allow → `HALF_OPEN`, trial 1 (row 6). t=332 success (row 11, 1 of 2). t=334 allow → trial 2 (row 8). t=336 success (row 12) → `CLOSED`, multiplier 1.

**T2, HTTP 429 that never clears (doubling and cap).** Opens at t=0 for 60 s. Each trial at expiry fails (row 14): 120 s (×2, until 180), 240 s (×4, until 420), 480 s (×8, until 900), 960 s (×16, until 1 860), then 960 s again (cap, until 2 820).

**T3, success resets the count (site, threshold 5).** Four timeouts (count 4), one success (row 2, count 0), four timeouts (count 4): still `CLOSED`. One more timeout (row 4) → `OPEN` for 15 s.

**T4, concurrent failures counted once (`google.detail`, 3 in flight).** 429 arrives at t=10.0 (count 1), t=10.1 (row 4, `OPEN` until 70.1), t=10.2 (row 7, ignored). `open_until` and multiplier are unchanged by the third.

**T5, mixed trials.** `OPEN` (captcha) until 300. t=300 trial 1; t=301 trial 2; t=302 allow → denied, 5 s (row 9). t=303 trial 1 succeeds (1 of 2). t=304 trial 2 fails with `HTTP_5XX` (row 14) → `OPEN`, multiplier 2, cooldown 30 × 2 = 60, until 364.

**T6, restart and a lost trial.** `OPEN` at t=0 until 300, saved. The process dies at t=50 and restarts at t=120: first allow loads the row → denied, 180. t=300 and t=301: two trials granted, both tasks are cancelled by a job cancel before reporting. t=310 allow → denied (row 9). t=422 allow → lease expired (row 10) → trial granted; t=424 success; t=425 trial; t=427 success → `CLOSED`. After 3 600 idle seconds the row is swept.

## B4. ProxyPool

**Source.** `settings.proxies` (S; env `LEADATLAS_PROXIES`, comma-separated) plus the list saved through `PUT /settings/proxies`. The pool is rebuilt at process start and at the start of each `run_job`.

**Parsing and validation** (`parse_proxies(urls) -> tuple[Proxy, ...]`, raises `ConfigError` listing every bad entry by masked label):

| Rule | Detail |
|---|---|
| Form | `scheme://[user[:password]@]host:port`; no path beyond `/`, no query, no fragment |
| Scheme | `http`, `https`, `socks5` only. Anything else (including `socks5h`, `socks4`) is rejected |
| Host, port | Host non-empty; port required, 1 … 65 535 |
| Credentials | Percent-decoded. Allowed for `http` and `https` |
| SOCKS5 with credentials | Rejected at configuration time: "SOCKS5 proxies with a username or password are not supported, because Chrome cannot authenticate to a SOCKS proxy. Use an HTTP(S) proxy with credentials, or a SOCKS5 proxy without credentials. Entry: socks5://***@host:1080" |
| Duplicates, size | Same scheme, host, port, user → kept once. At most 100 entries |

`Proxy.label` is `scheme://host:port`, plus ` (auth)` when credentials exist, plus ` #n` for duplicates (`n` counts up from 2). It contains neither user name nor password. `Proxy.url` is a `SecretStr`, so `repr` and `str` are masked. Only `label` is ever logged or returned by the API.

**`acquire(scope)`.** `scope` is an opaque string chosen by the caller (`google.search`, `google.detail`, `site`). The caller acquires once per unit of work (one cell, one detail call, one site) and keeps that proxy for the whole unit.

1. No proxies configured, or `scope == "nominatim"` → `None` (direct).
2. Each scope has its own cursor. Advance it and return the next proxy that is not quarantined.
3. If all are quarantined, return the one whose quarantine ends first and log `proxy.all_quarantined` at warning. The pool never falls back to a direct connection when proxies are configured.

**`report(proxy, ok)`.** `ok=True` → failure count 0. `ok=False` (connect error, 407, timeout through the proxy, or a block signal seen through it) → count + 1; at `proxy_fail_threshold` (S, 3) the proxy is quarantined for `proxy_quarantine_s` (S, 300) × 2^(times quarantined − 1), capped at 3 600 s. After release it is on probation: one more failure quarantines it again. State is in memory only.

**Handing a proxy to clients.**

- Playwright: `to_playwright_proxy(proxy)` returns `{"server": "scheme://host:port", "username": …, "password": …}` (credential keys only when present) for `browser.new_context(proxy=…)`. One context per unit of work.
- httpx: `to_httpx_proxy(proxy)` returns the full URL string for `httpx.AsyncClient(proxy=…)`. The proxy is fixed per client, so callers keep one client per `label`. SOCKS needs the `httpx[socks]` extra.

Limitation recorded on purpose: breaker keys are per target, not per proxy. With proxies configured, a block through one proxy still counts against `google.search`. Per-proxy keys are a later extension.

## B5. Canary and drift

### B5.1 What a run executes

Fixed query from settings (S): `canary_keyword="cafe"`, `canary_center="40.7580,-73.9855"`, `canary_zoom=15`, language `en`, country `US`. The runner builds one `Cell` (`id="canary"`, bbox ± 0.01° around the centre, depth 0) and `CellQuery(max_results=20)`.

`CanaryRunner.run(mode)`:

1. Disabled (`canary_enabled=false`) → return. A run of this mode started under 60 s ago → return.
2. Any job `RUNNING` → store `SKIPPED("busy")` (the job's own drift accounting covers this period).
3. `breaker.allow("google.search")` denied → store `SKIPPED("breaker_open")`. No request is sent.
4. `limiter.acquire`, then `collect` with `collectors[FAST]` (mode `fast`) or `collectors[DETAILED]` (mode `browser`) inside `gates.google_search`, bounded by `race_sleep(clock, …, 60)`.
5. Block → `record_failure`, block event, outcome `BLOCKED`. `FormatChanged` → outcome `FAIL`, `format_changed=true`. Timeout or other exception → outcome `ERROR`. Otherwise `record_success` and evaluate (B5.3).
6. Mode `fast` only: one detail probe, `detail.enrich(first place, {"phone_raw","website_url","hours"})` through the `google.detail` gate, breaker, and limiter. A block or exception adds a `WARN` reason; an empty `filled` is informational.
7. Store one `canary_run` row and one `parser_drift` sample (`source="canary"`). Log `canary.finished`.

A fast run sends 2 requests; a browser run loads one search page. The canary never retries and never waits on a breaker.

### B5.2 Schedule

| Mode | Interval | Jitter |
|---|---|---|
| `fast` | `canary_fast_interval_s` (S) 21 600 (6 h) | ± 10 % |
| `browser` | `canary_browser_interval_s` (S) 86 400 (24 h) | ± 10 % |

Each stored run carries `next_due_at`, computed by the runner with `Rng`: normal → `started_at + interval × (1 + uniform(-0.1, 0.1))`; `FAIL` not yet confirmed → `started_at + canary_confirm_delay_s` (S, 900); `SKIPPED`, `BLOCKED`, `ERROR` → `started_at + interval / 4`. `CanaryScheduler.due(now)`, called by the maintenance loop, enqueues `run_canary` for a mode when `now >= last.next_due_at`, or, when no run exists, once the worker has been up for a start delay drawn once from `uniform(60, 600)` seconds. The schedule survives restarts because it is read from the table.

### B5.3 Assertions

Fill rate of a field = places with a non-null value / places. Fallback ratio = `fallback_hits[field]` / places.

| # | Assertion | Threshold | On violation |
|---|---|---|---|
| A1 | No block | `result.block is None` | outcome `BLOCKED` |
| A2 | Non-empty | `len(places) >= canary_min_places` (S, 10) | `FAIL` |
| A3 | Critical fields | `name` 1.00, any id 1.00, `location` 0.95, `primary_category` 0.90, `address.full` 0.85 | `FAIL` |
| A4 | Important fields | `rating` 0.60, `review_count` 0.60, `phone_raw` 0.30, `website_url` 0.25 | `WARN` |
| A5 | Fallback-hit ratio per field | ≤ `canary_max_fallback_ratio` (S, 0.20) | `WARN` |
| A6 | Parser warnings | `len(warnings) <= 0.2 × len(places)` | `WARN` |

Thresholds live in `canary_min_fill` (S). The values are starting points and are calibrated in Phase 0 against recorded fixtures of the canary query. Outcome is the worst violation: `PASS`, `WARN`, `FAIL`.

### B5.4 Stored rows and alert levels

`canary_run`: `id`, `mode`, `started_at`, `finished_at`, `duration_ms`, `outcome` (`PASS`, `WARN`, `FAIL`, `BLOCKED`, `ERROR`, `SKIPPED`), `reasons`, `places`, `fill_rates`, `fallback_ratios`, `block_kind`, `format_changed`, `next_due_at`. `parser_drift`: `id`, `source` (`canary` or `job`), `ref_id`, `stage`, `recorded_at`, `places`, `fill` (field → non-null count), `fallback_hits`, `warnings`, `format_changed`. No scraped content is stored in either.

| Level | Canary (`GET /health/canary`) | Parser (`GET /health/parser`, last 24 h, at least 40 places) |
|---|---|---|
| `critical` | Last completed run has `format_changed`; or the last two completed runs of a mode are both `FAIL` | A `format_changed` sample with no later passing canary; or a trip-wire field below 0.5 |
| `warn` | Last completed run is `WARN` or an unconfirmed `FAIL`; last run `BLOCKED` or `ERROR`; no completed run for 3 × interval | Any fallback ratio above 0.20; or a critical field below its A3 threshold |
| `ok` | Otherwise | Otherwise |

"Completed" excludes `SKIPPED`, `BLOCKED`, `ERROR`. With `canary_enabled=false` the canary level is reported as `disabled` and counts as `ok` overall.

### B5.5 Per-job drift accounting

`DriftCounter` (in `RunContext`) adds, for every `CollectResult` and `DetailResult`: places, non-null counts for the A3 and A4 fields, `fallback_hits` (CR-6), warning count. `DriftRecorder.record_job(job_id, counter)` writes one `parser_drift` sample at the end of collect and one at the end of detail (`source="job"`).

**Trip-wire.** After each cell: if places ≥ `drift_trip_min_places` (S, 40) and the fill rate of `location` or `primary_category` is below `drift_trip_min_fill` (S, 0.5), the job raises `stop.request(FORMAT_CHANGED, scope="stage")` and writes a sample with `format_changed=true`. This stops a job from quietly filling the database with hollow records. `record_format_changed` is also called when a collector raises `FormatChanged`.

## B6. Health model

`HealthService.snapshot() -> HealthSnapshot`. Overall `status` is the worst component level (`ok`, `warn`, `critical`).

| Component | Content | Level rule |
|---|---|---|
| `database` | Ping result, latency ms | `critical` if unreachable |
| `worker` | `last_seen_at` of the worker heartbeat row, age | `critical` if older than 120 s (jobs will not run) |
| `breakers` | `google.search`, `google.detail`, `nominatim` always listed (`CLOSED` when no row); for `site:*` the count of open ones and the 20 most recent. Each: state, `last_cause`, `retry_after_s`, multiplier, `opened_at` | `warn` if a Google breaker is `OPEN` or `HALF_OPEN` |
| `canary` | Last run per mode: outcome, `started_at`, age, reasons, `next_due_at` | B5.4 |
| `parser` | Per field fill rate and fallback ratio over 24 h, last `format_changed` time | B5.4 |
| `queue` | `QueueStats`: ready and running per task, age of the oldest ready task, dead in 24 h | `warn` if the oldest ready task is older than 300 s with a free slot, or any dead task in 24 h |
| `blocks` | Last 20 block events (target, kind, `observed_at`, `job_id`), counts for 1 h and 24 h | `warn` if any in the last hour |

Endpoints (08): `GET /health` returns status, component levels, `queue`, `blocks`; `/health/breakers`, `/health/canary`, `/health/parser` return the detailed component. No response contains a proxy URL, a secret, or scraped content.

## B7. Logging

`structlog`, JSON lines on stdout, one event per line, configured once by `configure_logging(settings, service)`.

| Field | Rule |
|---|---|
| `ts`, `level`, `event`, `service`, `version` | Always. `ts` is ISO 8601 UTC with milliseconds; `event` is a dotted name such as `cell.finished`; `service` is `worker`, `api`, or `cli` |
| `job_id`, `stage` | Mandatory on every line emitted inside a job run. Bound with `structlog.contextvars` in `JobRunner.run` and at each stage start, so tasks created afterwards inherit them |
| `cell_id`, `keyword` | Mandatory inside cell processing (`bound_contextvars` in the worker) |
| `target` | Mandatory on every line about a remote call, limiter wait, breaker decision, or block |
| `task_id`, `attempt` | Mandatory inside a queue handler |
| `duration_ms`, counts | On every `*.finished` event |

Redaction processors, applied to every event in this order:

1. Keys matching `(?i)password|passwd|secret|token|authorization|cookie|api[_-]?key|dsn|database_url|proxy_url` → value `"***"`.
2. Keys `html`, `body`, `raw`, `payload`, `content` are removed and replaced by `<key>_len`. Scraped page bodies, Google payloads, and email bodies are never logged at any level.
3. In every string value, URL user info `://user:pass@` → `://***@`. Proxies are logged by `label` only.
4. Strings longer than 500 characters are truncated with a `…[+n]` suffix.
5. Exceptions are rendered as structured tracebacks without local variables; the message passes through rules 3 and 4.

Lead contact values (emails, phone numbers) are logged only at `DEBUG` and masked (`j***@example.com`); other levels log counts.

| Level | Used for |
|---|---|
| `DEBUG` | Per-request detail, limiter waits. Off by default (`log_level` (S) = `INFO`) |
| `INFO` | Lifecycle: `job.started`, `stage.started`, `cell.finished`, `job.finished`, `task.claimed`, `canary.finished` (pass) |
| `WARNING` | Remote conditions and degraded results: `block.detected`, `breaker.opened`, `block.wait`, `cell.saturated_unsplit`, `proxy.quarantined`, canary `WARN`, a `PARTIAL` finish |
| `ERROR` | Unexpected exceptions caught at a boundary, `job.failed`, `task.dead`, `format.changed`, canary `FAIL` |
| `CRITICAL` | The process cannot continue: invalid configuration, database unreachable at start |

A block is a `WARNING`, never an `ERROR`: it is an expected remote condition.

---

# Part C — shared

## C1. Storage requirements (for 05)

| Table or column | Columns and constraints |
|---|---|
| `job.cancel_requested`, `job.area` | `boolean not null default false`; `jsonb null` (`GeoArea`) |
| `job_cell` | Unique `(job_id, keyword, cell_id)`; `status`, `found`, `new` |
| `task_queue` | `id bigserial pk`, `task text`, `payload jsonb`, `dedup_key text null`, `status text` (`ready`, `running`, `done`, `dead`), `attempts int default 0`, `max_attempts int`, `run_at timestamptz`, `locked_by text null`, `locked_until timestamptz null`, `last_error text null`, `created_at`, `updated_at`, `finished_at`. Indexes: `(status, run_at)`; unique `(dedup_key) WHERE status = 'ready'`; unique `(dedup_key) WHERE status = 'running'` |
| `breaker_state` | `target text pk` plus the `BreakerRecord` fields of B3.1 |
| `canary_run`, `parser_drift` | As in B5.4; index on `(mode, started_at desc)` and `(recorded_at)` |
| `block_event` | `id`, `target`, `kind`, `detail`, `job_id null`, `observed_at`; rows older than 30 days purged |
| `worker_heartbeat` | `worker_id text pk`, `started_at`, `last_seen_at` |

## C2. Test plan

All tests use `FakeClock`, `FakeRng`, and in-memory fakes of every port; no network, no real sleep. Requirements on the fakes: `FakeClock.sleep` registers a waiter and suspends; when every task is blocked on the clock, the clock jumps to the earliest wake time (auto-advance), so concurrent timing is deterministic. `FakeRng.uniform` returns the midpoint unless scripted. `ScriptedCollector` takes a script keyed by cell order or cell id, each entry a list of `CollectResult` or exceptions consumed per attempt, and records calls, timestamps, and whether a call was cancelled. `FakePlanner` yields a 3 × 3 grid (9 cells) and children `<id>.0` … `<id>.3`. `FakeBrowsers` records `close_contexts` calls.

| Test | Proves |
|---|---|
| **Pipeline** | |
| `test_happy_path_completed` | 9 clean cells → `COMPLETED`, stage `DONE`, no `stop_reason`, counters equal the fakes' totals |
| `test_block_at_cell_3_retries_then_recovers` | Cell 3 blocks twice then succeeds: waits are 30 then 90 fake seconds, cell `DONE`, job `COMPLETED` |
| `test_block_persists_partial_blocked` | Every call blocks: sequence and timestamps match the A5 table, 4 requests, `PARTIAL(BLOCKED)`, unattempted cells `PENDING` |
| `test_block_keeps_places` | Places returned with a block are linked |
| `test_three_blocked_cells_stop` | Short cooldowns, 3 cells end `BLOCKED` → stage stop, later cells `PENDING` |
| `test_saturated_cell_5_splits` | Cell 5 saturated → `SPLIT`, 4 children searched, `cells_total` 13 |
| `test_split_respects_max_depth_and_max_cells` | No split at `max_depth` or past the cell budget; cell `DONE`, warning event |
| `test_max_results_exact` | `max_results=25`: exactly 25 in-area results, remaining cells `SKIPPED`, `PARTIAL(MAX_RESULTS)`, enrich and score ran |
| `test_max_results_truncation_recollect` | Hint-truncated cell with duplicates is collected once more with `max_results=None` |
| `test_deadline_partial` | Deadline during collect → `PARTIAL(MAX_DURATION)`, in-flight cell finished within grace, score ran, enrich did not |
| `test_deadline_interrupts_block_wait` | A 300 s cooldown wait ends at the deadline |
| `test_cancel_mid_collect` | Cancel during a collect call: call cancelled, `close_contexts` called, cell back to `PENDING`, job `CANCELLED` within one poll interval, no score |
| `test_cancel_pending_job` | CAS `PENDING` → `CANCELLED`; the queued task is a no-op |
| `test_cancel_not_overwritten_by_completion` | Cancel observed as the last cell ends → `CANCELLED`, not `COMPLETED` |
| `test_format_changed_partial` | Collector raises `FormatChanged` → `PARTIAL(FORMAT_CHANGED)`, detail skipped, enrich ran, drift sample written |
| `test_drift_tripwire` | 40 places without `location` → stage stop `FORMAT_CHANGED` |
| `test_error_budget_consecutive` | 3 cells raise → `PARTIAL(ERROR_BUDGET)`, cells `FAILED` |
| `test_single_failed_cell_partial` | One cell raises, rest clean → `PARTIAL(ERROR_BUDGET)`, never `COMPLETED` |
| `test_bad_place_does_not_fail_cell` | One place raises in upsert → cell `DONE`, error counted |
| `test_unexpected_exception_failed` | Planner raises → `FAILED` with `error`, saved rows kept |
| `test_location_not_found_failed` | `FAILED`, `error` starts with `location_not_found` |
| `test_hybrid_detail_only_missing` | Detail called only for results missing a required field, with the right `needed` set |
| `test_detail_block_stops_stage_only` | 3 blocked detail calls → `PARTIAL(BLOCKED)`, enrich and score ran |
| `test_enrich_once_per_domain_and_cache` | Two businesses, one domain → one crawl; fresh cached profile → no crawl; old failure profile → crawl |
| `test_verify_once_per_mail_domain` | Verifier called once per domain; flags follow `CheckOutcome`; failed check sets no flag |
| `test_progress_throttled` | 50 changes in 0.5 fake s → 1 write; writes never closer than 1.0 s; final state always written |
| **Resume and recovery** | |
| `test_resume_after_crash` | Runner killed mid-cell 4; new run: `reset_running_cells` returned 1, cells 1–3 not collected again, no duplicate rows, `COMPLETED` |
| `test_crash_between_add_children_and_split` | Replay re-adds no children; `cells_total` correct |
| `test_resume_partial_blocked` | `prepare_resume` resets `BLOCKED` cells; only those are collected |
| `test_resume_while_breaker_open` | No request sent; `PARTIAL(BLOCKED)` again; cells `PENDING` |
| `test_resume_conflicts` | `COMPLETED`, `RUNNING`, `PENDING` → `Conflict` |
| `test_rerun_every_stage_idempotent` | Running the whole pipeline twice leaves identical row counts |
| `test_recover_on_start` | `RUNNING` job with no task → cells reset and task enqueued; `PENDING` job without task enqueued |
| **Queue (group Q, run against every adapter)** | |
| `test_enqueue_dedup_ready` / `test_enqueue_while_running_waits` | Dedup on waiting tasks; a duplicate of a running task waits and never runs concurrently |
| `test_lease_expiry_redelivers` | No heartbeat for 120 s → reclaimed, attempt 2 |
| `test_heartbeat_lost_cancels_handler` | Heartbeat returns `False` → handler cancelled |
| `test_max_attempts_dead_marks_job_failed` | Third expiry → `dead`, job `FAILED("worker_crashed…")` |
| `test_fail_backoff` | `run_at` = 30, 60 s after failures 1 and 2 |
| `test_shutdown_releases_without_attempt` | SIGTERM path: job stays `RUNNING`, cells reset, task `ready`, attempts unchanged |
| `test_job_concurrency_one` | Two `run_job` tasks run strictly one after the other; an export runs alongside |
| **Events** | |
| `test_signals_and_sse_fallback` | With signals: `snapshot`, `progress`, `cell`, `done` in order. With the listener down: same `progress` and `done` by polling within 2 s |
| **Rate limiter** | |
| `test_min_interval_and_jitter` | 5 acquires on `google.search` with scripted jitter are spaced exactly `2.0 + jitter` |
| `test_fifo_fairness` / `test_targets_independent` | Waiters served in arrival order; `site:a` never delays `site:b` |
| `test_cancelled_waiter_consumes_no_slot` | Next waiter gets the slot at the original time |
| `test_token_bucket` | Capacity 5, refill 1 per 12 s: 6th acquire waits until a token exists |
| `test_unknown_target_raises` | `InvalidInput` |
| **Breaker** | |
| `test_breaker_row_1` … `test_breaker_row_15` | One parametrised test per row of B3.2 against the pure `step` |
| `test_timeline_T1` … `test_timeline_T6` | Each timeline of B3.5 end to end, including persistence across a simulated restart |
| `test_concurrent_failures_single_open` | 3 concurrent `record_failure` → one open, one save for the transition |
| `test_healthy_path_no_db_write` | 100 allow + success on a closed breaker → 0 saves |
| **Proxy, canary, health, logging** | |
| `test_proxy_parse_matrix` | Valid forms accepted; `socks5` with credentials, bad scheme, missing port rejected with the masked message |
| `test_proxy_never_leaks_password` | `repr`, `str`, `label`, log output, and `ConfigError` text contain no password or user name |
| `test_round_robin_per_scope` / `test_quarantine_and_probation` / `test_all_quarantined_not_direct` | Rotation, health marking, never `None` when proxies exist |
| `test_canary_pass_warn_fail` | A2–A6 each produce the specified outcome |
| `test_canary_skips_when_breaker_open_or_busy` | `SKIPPED` row, zero collector calls |
| `test_canary_schedule` | `next_due_at` for normal, fail-confirm, and skipped runs; start delay; survives restart |
| `test_health_levels` | Each row of B5.4 and B6 yields the stated level |
| `test_log_redaction` / `test_log_mandatory_fields` | Rules 1–5 of B7; `job_id`, `stage`, `cell_id`, `target` present where required |

## C3. Acceptance criteria

- [ ] `mypy --strict`, ruff, and import-linter pass; `jobs` and `reliability` import only `domain` and third-party packages.
- [ ] No call to `datetime.now`, `asyncio.sleep`, `asyncio.timeout`, `time.*`, or `random.*` outside `reliability/clock.py` (enforced by a lint test).
- [ ] Every test in C2 exists and passes; branch coverage ≥ 90 % for both modules, 100 % for `breaker_policy.py` and `canary_rules.py`.
- [ ] No test can produce `COMPLETED` when any cell is not `DONE` or `SPLIT`, or when a stop reason was raised (property test over random collector scripts).
- [ ] `stop_reason` is set iff status is `PARTIAL` or `CANCELLED`; `error` iff `FAILED` (same property test).
- [ ] Running any job twice, or killing it at any `await` and resuming, never duplicates a `business`, `job_result`, `job_cell`, `website`, or `lead_score` row (fault-injection test over 50 random kill points).
- [ ] Cancel leaves zero open browser contexts and reaches `CANCELLED` within 5 s in the integration test against the fake Google server.
- [ ] A job row receives at most one progress write per second.
- [ ] On a persistent block the job sends no more than 6 requests to the blocked target before ending `PARTIAL(BLOCKED)`.
- [ ] Breaker state survives a worker restart (integration test with PostgreSQL).
- [ ] `kill -9` of the worker during a job, then restart: the job continues without manual action and finishes.
- [ ] `SIGTERM` exits within 30 s with the job left `RUNNING` and resumable.
- [ ] The queue contract tests pass on the adapter chosen by ADR-0002.
- [ ] No log line, API response, or exception message contains a proxy password, SMTP password, database URL, or page body.
- [ ] Every file in both modules is under about 300 lines.

## C4. Pitfalls to design against

| Pitfall (source) | Guard |
|---|---|
| Timeout or inactivity exit reported as success (gosom) | Finish table in A4.8; property test in C3 |
| Jobs stuck in "working" after restart (gosom) | `recover_on_start`, lease expiry, periodic recovery |
| Restart marks running jobs cancelled instead of resuming (SherlockMaps) | Job stays `RUNNING`; cells reset; task redelivered |
| Cancel only flips a flag; browser keeps running; completion overwrites the status (SherlockMaps) | Hard stop cancels tasks, closes contexts; final status by CAS from `RUNNING` with `CANCELLED` first in the table |
| `max_results` accepted but ignored (SherlockMaps) | Enforced in three places, exact (D8) |
| Each background task pops "the next job", so jobs overlap (SherlockMaps) | Task carries its own `job_id`; slots enforce `job_concurrency` |
| No block detection or backoff (gosom) | A5; block is data on every result |
| Rerunning right after a block extends it (kit) | Persisted breaker; resume while open sends nothing (A5.4) |
| "Format changed" retried pointlessly (kit) | `FORMAT_CHANGED` stops Google stages; no retry |
| Breaker read-modify-write races; failures counted twice (ghostmap) | Per-target lock, pure `step`, rows 7 and 13, single recording layer (A4.1) |
| Breaker opens on one transient failure, or never recovers (ghostmap) | Threshold before open; half-open trials; trial lease (row 10); entry expiry |
| Breaker or queue state lost on restart (ghostmap) | Write-through `breaker_state`; queue in PostgreSQL |
| Optional fields tripping the breaker (ghostmap) | Site failures are data; they never touch Google breakers or the job status |
| Abandoned cells counted as completed (ghostmap) | Unsearched cells stay `PENDING` / `BLOCKED` / `SKIPPED`; only a clean collect gives `DONE` |
| Empty sea cells mistaken for saturation or a block (ghostmap) | Zero results without a block signal is `DONE`; only the collector may raise `EMPTY_ANOMALY` |
| Falsy-default bugs dropping 0 or empty values (ghostmap) | Budgets and counters compare with `is None`, never truthiness |
| Higher concurrency raises blocking (gosom) | Defaults 1 and 3; process-global gates; `job_concurrency` shares, not multiplies, the budget |
| One bad record aborts the run (GMapsScraper lesson) | Per-place boundary in ingest |
| Proxy password in logs; SOCKS5 auth failing inside Chrome (kit, PLAN) | `label` only, redaction rule 3, rejection at configuration time |
| Silent fall back to a direct connection when proxies fail | `acquire` never returns `None` while proxies are configured |
| Selector or path rot unnoticed (maigret self-check idea) | Canary, per-job drift samples, trip-wire, `/health/parser` |
| Rate-limit read as "does not exist" (socialscan) | Failed mail checks set no flag (A4.7) |

## C5. Contract change requests

**Resolved — see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md).** Accepted: CR-2, 3, 5, 6, 9, 12, 13, 15a, 15b, 15d. Accepted with modifications: CR-1 (`transition` replaces `set_status`), CR-4 (`JobCounts` also has `cells_truncated`; absorbs 05's `count_cells`), CR-7 (one port `WebsiteClassifier`, merged with 04's `DomainNamer`), CR-10 (enums `CanaryMode`, `CanaryOutcome`, `DriftSource`), CR-11 (`JobSignalType` enum), CR-14 (callers pass `sort=DISTANCE`), CR-15c (no crawler parameter; tech stripped before save), CR-16 (named `cells_truncated`, with `TruncationReason`). Rejected: CR-8 (`ScoreRepo.save_many` instead). The table is kept for reference.

| # | Request (file `domain/…`) | Why |
|---|---|---|
| CR-1 | `JobRepo.transition(job_id, *, expected: frozenset[JobStatus], to: JobStatus, stop_reason: StopReason \| None = None, error: str \| None = None) -> bool`. Compare-and-set; sets `started_at` on the first move to `RUNNING` and `finished_at` on terminal states | Cancel-versus-start and cancel-versus-finish races (A2) |
| CR-2 | `JobRepo.prepare_resume(job_id) -> bool`, atomic, as specified in A6 | No way to clear the cancel flag or reset `BLOCKED`/`FAILED` cells today |
| CR-3 | `JobRepo.list_unfinished()` returns jobs in `PENDING` and `RUNNING` (comment in 01 says `RUNNING` only) | Repair of a lost enqueue |
| CR-4 | Model `JobCounts(cells: dict[CellStatus, int], cells_by_keyword: dict[str, int], results_total: int, results_in_area: int, results_new: int)` and `JobRepo.get_counts(job_id) -> JobCounts`. `results_new` may be derived as "linked to this job and `business.created_at >= job.started_at`" | Truthful counters and budget after a restart; finish decision |
| CR-5 | `Job.area: GeoArea \| None = None` and `JobRepo.set_area(job_id, area: GeoArea) -> None` | Resume must use the same area and must not depend on Nominatim |
| CR-6 | `CollectResult.fallback_hits: dict[str, int] = {}` and `DetailResult.fallback_hits: dict[str, int] = {}` | Drift accounting; `ParseResult` is not visible to `jobs` |
| CR-7 | Port `WebsiteClassifier` (enrich, pure): `classify(url: str \| None) -> WebsiteKind`; `registrable_domain(url: str) -> str \| None` | 01 section 6 says "classify website" but names no port |
| CR-8 | `BusinessRepo.save_scores(items: Sequence[tuple[BusinessId, LeadScore]]) -> None` | 01 section 6 says "persist" but no method exists |
| CR-9 | `JobRepo.list_detail_candidates(job_id, required: frozenset[str], recheck_after_s: int) -> Sequence[tuple[BusinessId, Place]]` and `BusinessRepo.mark_detail_checked(business_id, at: datetime) -> None` | Detail stage idempotency; avoids repeat requests for places that truly lack a field |
| CR-10 | Port `HealthRepo` (storage) with models `BreakerRecord`, `CanaryRun`, `DriftSample`, `BlockEvent`: `load_breaker`, `save_breaker`, `list_breakers`, `delete_breakers_idle_since`, `add_canary_run`, `last_canary_runs(mode, limit)`, `add_drift_sample`, `drift_samples_since`, `add_block_event`, `recent_block_events(limit)`, `touch_worker(worker_id, at)`, `last_worker_seen()` | Persistence for B3, B5, B6 |
| CR-11 | Model `JobSignal(job_id: JobId, type: str, data: Mapping[str, JsonValue])` and port `JobSignals`: `async publish(signal) -> None`; `subscribe(job_id) -> AsyncIterator[JobSignal]` | A8 |
| CR-12 | Port `BrowserLifecycle`: `async close_contexts() -> int` (idempotent; returns how many were open) implemented by `maps` and `enrich` | Enforceable "real cancel" |
| CR-13 | Model `QueueStats(ready: dict[str, int], running: dict[str, int], oldest_ready_age_s: float \| None, dead_24h: int)` and `TaskQueue.stats() -> QueueStats` | Health queue depth |
| CR-14 | `LeadFilter` (05) supports `job_id`, `in_area`, `website_kind`; in a job context `stream` orders by `distance_m` ascending, nulls last | Enrich and score stages |
| CR-15 | Clarify in 01: (a) `GridOptions.max_cells` is per `(job, keyword)`; (b) the `in_area` rule of A4.5, including unknown location → `True`, or name a coverage function for it; (c) `SiteCrawler.crawl` has no `detect_tech` parameter although `JobSpec.detect_tech` exists; (d) `WebsiteProfile` does not record the `EnrichMode` it was crawled with, so a `DEEP` job can be served a cached `KEY_PAGES` profile | Ambiguities found while specifying |
| CR-16 | Optional: `Progress.cells_capped: int = 0` (saturated cells that could not split) | Visible coverage limit |

## C6. Settings

All accepted; final names and types in 01 §7.6 (`canary_center` is a `GeoPoint`, `canary_min_fill` a `CanaryFill` with `critical` and `important` maps, `rate_buckets` maps a target class to `TokenBucketSpec`).

| Setting | Default | Reason |
|---|---|---|
| `job_concurrency` | 1 | Jobs run one at a time; named in the brief |
| `aux_task_concurrency` | 2 | Exports, campaigns, canary are not starved by a long job |
| `queue_poll_interval_s` | 1.0 | Claim loop period |
| `queue_visibility_timeout_s` / `queue_heartbeat_interval_s` | 120 / 30 | Lease length and renewal; four missed beats before redelivery |
| `queue_single_worker` | true | Enables instant orphan release at start; documents the single-process assumption |
| `queue_done_retention_s` | 604 800 | Purge of finished tasks |
| `shutdown_grace_s` | 25 | Fits a 30 s container stop period |
| `progress_min_interval_s` | 1.0 | Progress write throttle |
| `cancel_poll_interval_s` | 1.0 | Cancel latency bound |
| `stop_grace_s` | 30 | Lets an in-flight cell finish at the deadline (a detailed cell measures about 23 s) |
| `block_max_wait_s` | 600 | Longest single wait for a Google cooldown before ending `PARTIAL(BLOCKED)` |
| `error_budget_consecutive` / `error_budget_total` | 3 / 10 | Error budget per stage |
| `detail_recheck_ttl_s` | 2 592 000 | Do not re-request details for 30 days |
| `website_failure_ttl_s` | 86 400 | Failed site profiles are retried after a day, not 30 (one name shared with 04 and 05; was `website_error_ttl_s`) |
| `sse_poll_interval_s` / `sse_heartbeat_s` | 2.0 / 15 | SSE fallback and keep-alive |
| `breaker_trial_timeout_s` | 120 | Lease of an unreported half-open trial |
| `breaker_half_open_retry_s` | 5 | `retry_after_s` while trials are in flight |
| `breaker_entry_ttl_s` | 3 600 | Idle entry expiry |
| `rate_buckets` | `{}` | Optional token buckets, target class → (capacity, refill per second) |
| `proxies` | `()` | Proxy URLs; empty means direct |
| `proxy_fail_threshold` / `proxy_quarantine_s` | 3 / 300 | Proxy health marking |
| `canary_enabled` | true | Switch |
| `canary_keyword`, `canary_center`, `canary_zoom` | `cafe`, `40.7580,-73.9855`, 15 | Fixed known-answer query |
| `canary_fast_interval_s` / `canary_browser_interval_s` | 21 600 / 86 400 | Schedule |
| `canary_confirm_delay_s` | 900 | Confirm a failure before `critical` |
| `canary_min_places`, `canary_min_fill`, `canary_max_fallback_ratio` | 10, table in B5.3, 0.20 | Assertions |
| `drift_trip_min_places` / `drift_trip_min_fill` | 40 / 0.5 | In-job trip-wire |
| `log_level` | `INFO` | Logging |
