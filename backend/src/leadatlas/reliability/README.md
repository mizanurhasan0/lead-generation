# leadatlas.reliability

Purpose: pacing, failure isolation and self-checks for every remote target, plus health and
logging. Spec: `docs/spec/06-jobs-reliability.md` Part B. Imports only `leadatlas.domain`
(import-linter contracts); every collaborator is injected by `bootstrap.py`.

| File | Public API |
|---|---|
| `clock.py` | `SystemClock`, `SystemRng` (the only file allowed to touch real time or `random`) |
| `limits.py`, `rate_limiter.py` | `TargetLimit`, `LimitTable`, `limits_from_settings`, `LocalRateLimiter` (`RateLimiter` port), `TokenBucket` |
| `breaker_policy.py` | Pure: `BreakerPolicy`, `cause_from_block`, `step` (rows 1–14 of B3.2), `is_expired` (row 15) |
| `breaker.py` | `PersistentCircuitBreaker` (`CircuitBreaker` port): per-target locks, write-through to `HealthRepo`, `sweep()` |
| `proxy.py`, `proxy_pool.py` | `parse_proxies`, `mask_url`, `to_playwright_proxy`, `to_httpx_proxy`, `RoundRobinProxyPool` (`ProxyPool` port) |
| `canary_rules.py` | Pure: `evaluate` (A1–A6), `CanaryThresholds`, fill-rate helpers |
| `canary.py`, `canary_schedule.py` | `CanaryRunner(CanaryDeps).run(mode)`, `CanaryScheduler.due(now)`, `TASK_RUN_CANARY` |
| `drift.py` | `DriftCounter`, `TripWire`, `DriftRecorder` |
| `health*.py` | `HealthService.snapshot()`, `HealthSnapshot` and component models, pure level rules |
| `logging.py` | `configure_logging(settings, service, *, level=None, ...)`, redaction processors, `mask_email`, `mask_phone` |
| `timeout.py` | `run_with_timeout` on the injected `Clock` |

Wiring notes for `jobs` / `bootstrap`:

- `CanaryDeps.search_gate` / `detail_gate` are `Gates.google_search` / `Gates.google_detail`;
  `CanaryDeps.jobs` is the `JobRepo`. The `run_canary` task payload is `{"mode": "fast" | "browser"}`.
- `HealthService.db_ping` is an async callable from `storage` that raises `StorageError` when the
  database is unreachable; `worker_started_at` (optional) bounds the canary "never completed"
  warning. Queue slots are checked per pool: `run_job` against `job_concurrency`, all other
  tasks against `aux_task_concurrency`.
- Row ids come from an injected `IdFactory` (`CanaryDeps.new_id`, `DriftRecorder(..., new_id)`);
  production passes `reliability.new_uuid`.
- `configure_logging` also routes stdlib `logging` (httpx, asyncpg, uvicorn) through the same
  stamping and redaction chain as JSON lines. With `level=` it takes the level from the caller
  and needs no settings: the composition root uses it for the CLI (`-v` counts, stderr).
- Proxy labels are `scheme://host:port`, with ` (auth)` when credentials exist (the domain
  `Proxy` model forbids `@` in labels).

Tests: `make test` (unit tests in `backend/tests/unit/reliability/`, all on fake clocks).
