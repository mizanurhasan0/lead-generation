# Phase 1 contract decisions

Date: 2026-11-27. Scope: the Phase 1 modules (domain, maps, coverage, enrich, scoring, storage, jobs, reliability, export, cli).
Inputs: `change-requests.md` (including the Phase 0 spike DECISIONS), the "Contract change requests" sections of 02–07,
`spikes/findings.md`, ADR-0001/0003/0004. The result is written into [01-contracts.md](../01-contracts.md) (see its Changelog)
and the code in `backend/src/leadatlas/domain/`. Phase 2/3 requests (08, 09, 10) are out of scope unless a Phase 1 module needs them.

Verdicts: **A** = accepted, **AM** = accepted with modification, **R** = rejected, **D** = deferred to Phase 2/3 (not in the Phase 1 contract).

## 1. Cross-cutting rules

| # | Topic | Verdict | Decision and reason |
|---|---|---|---|
| X1 | Defaults for nullable fields (foundation note) | A | Rule in 01 §1: every field whose type includes `None` defaults to `None`; there is no "required but nullable" field. Non-nullable fields are required unless 01 lists a default. Collections default to empty only where 01 lists `= ()` / `= {}` (diagnostics and union fields); content collections stay required, because "empty" means "known empty" |
| X2 | Mappings in models (foundation note) | A | Typed as `Mapping[...]`, validated into an immutable `FrozenMap`, serialized as a plain dict |
| X3 | Language codes (foundation note) | A | Stay ISO 639-1, two lower-case letters (`^[a-z]{2}$`). Region subtags (`zh-CN`) are rejected in v1: Maps pins `hl=en` (`maps_force_hl_en`), so a richer code would change nothing. Revisit when a non-English parser exists |
| X4 | `PageDoc.page_kind` (foundation note) | A | New enum `PageKind`: `HOME, CONTACT, ABOUT, LEGAL, OTHER` |
| X5 | `CheckOutcome` invariants (foundation note) | A | Only "not succeeded ⇒ `valid` and `exists` are `None`" is enforced; other combinations are legal data |
| X6 | Settings names added by the foundation (`google_search_jitter_s`, `breaker_cooldown_max_multiplier`, `crawl_deep_max_depth`, `crawl_budget_s` as `CrawlBudget`, `google_detail_jitter_ms` as `IntRange`) | A | Adopted in 01 §7. `HOMEPAGE` crawls use the `key_pages` budget value |
| X7 | `ports` package, PROVISIONAL `LeadFilter` / `PageRequest` / `Page` | A | Replaced by the final 05 §8.1 definitions (see 05-CR2) |
| X8 | `TaskQueue` dedup semantics (foundation note) | A | 06 A7.4 semantics stated in 01 §4.1: a key already **waiting** is a no-op; a duplicate of a **running** task is queued and never runs concurrently |
| X9 | Collector per mode (found while cross-reading 02 §5 and 06 A4.4) | AM | `jobs` uses `collectors[spec.collect_mode]` for all three modes. 06 used the FAST collector for `HYBRID`, which would bypass 02's browser fallback. The canary keeps FAST and DETAILED |
| X10 | Website cache freshness: three rules and three TTL names (04 CCR-4 `website_cache_ttl_failed_s`, 05 `website_failure_ttl_s`, 06 `website_error_ttl_s`) | AM | One name, `website_failure_ttl_s` = 86 400. One rule, applied by `WebsiteRepo.get_fresh` (05 §5.2): conclusive statuses `HTTP, RENDERED, TOO_LARGE, NON_HTML, UNSAFE_TARGET` use `max_age_s`, every other status uses `min(max_age_s, website_failure_ttl_s)`. `jobs` additionally re-crawls when the profile has `mismatch=True` or a shallower `enrich_mode` (01 §6 step 4) |
| X11 | `mismatch` per listing or per domain (05 note, 04 CCR-4, OPEN) | AM | Stored per domain (latest attempt), never **reused**: a cached profile with `mismatch=True` is always re-crawled with the current listing's hints. Wrong websites are rare, so the extra crawl is cheap, and no listing name has to be stored with the profile |
| X12 | robots.txt in v1 (04 OPEN, owner decision) | AM | Respect robots.txt `Disallow`/`Allow` for our site user agent, RFC 9309 semantics, setting `crawl_respect_robots=true`. Fetching robots.txt is enrich-internal (no `SafeFetcher` contract change). Specified in 04 §4.10 |
| X13 | Remote exceptions | AM | `FormatChanged` stays the only remote condition raised by collectors. `GeocoderUnavailable` (03 CCR-5) is raised by the geocoder during planning; the job ends `FAILED` with `error="geocoder_unavailable: …"` and is resumable |

## 2. Spike decisions (Phase 0) applied to the contract and specs

| # | Topic | Verdict | Decision and reason |
|---|---|---|---|
| S1 | Saturation rule (observed cap 145, fast mode has a clear natural end) | AM | Fast: `PAGE_CAP` (we stopped while Google still sent full pages) ⇒ saturated; a natural end (short page, empty `root[64]`, no new key) ⇒ saturated only if `unique >= saturation_threshold`, because Google's own cap (about 120–145, not exact) also ends with a short page. Below the threshold a natural end proves the cell is exhausted. Browser: natural ends as fast; `TIME_CAP`/`ITERATION_CAP` ⇒ `unique >= threshold // 2`. Never saturated on block, budget or cancel; never with zero in-cell places. `saturation_threshold` default stays 100, range widened to 1..200. `fast_max_pages` raised 6 → 10 (hard cap 200 per cell, ADR-0001), so our own page cap no longer truncates at 120 |
| S2 | Browser mode (S3, ADR-0003) | A | Google is driven only by headed Chrome: `maps_browser_mode` = `headed_offscreen` (default) or `headed`; `headless` is removed for Google. Never rewrite the UA. At browser start the collector asserts `navigator.userAgent` has no `HeadlessChrome`, else `ConfigError`. The website renderer (04) stays headless (not Google) |
| S3 | ADR-0003 proposed `stop_reason=limited_view` | R | No new `StopReason`. With headed Chrome the limited view needs a HeadlessChrome UA, which the startup assert rejects. A limited view that still appears is a `limited_view` warning, counted by drift accounting and the canary (A4 `review_count` fill) |
| S4 | Fast transport headers (S1) | AM | Plain `httpx`, no cookies, no attestation header, ordinary browser headers and the User-Agent of the **installed** Chrome. New setting `maps_fast_user_agent` (`None` = read once from the installed Chrome at start). `maps_fast_transport` default stays `auto` (httpx first) |
| S5 | Scroll data source (S2, ADR-0004) | A | `maps_scroll_data_source` default `network` confirmed; `links` stays as the fallback branch |
| S6 | Record container and dead paths (S1, field table) | A | 02 primary locator becomes `root[64][i][1]`; the legacy `root[0][1][1:][14]` is a fallback. Removed from the path table: `34.1` (hours), `34.4.4` and `88.0` (status), `183.2.2.0` (plus code), scan `171.0` (thumbnail); `166` demoted out of `address.city` (it is "City, Region, Country"), `82.3` added as city fallback. Host is `www.google.com`; camera distance formula from S1 |
| S7 | `cid` derivation (S1) | A | `cid = int(data_id.split(":")[1], 16)` is the primary source for search records (no cid in them). Verified on one record only, so the place-page path stays a cross-check with the existing `canary:ids.cid_mismatch` warning |

## 3. Requests from 02-maps

| # | Request | Verdict | Reason |
|---|---|---|---|
| 02-C1 | `BlockKind.TIMEOUT`, `BlockKind.CONNECTION` | A | Transport failure after retries is a remote condition; `cause_from_block` maps same-named members |
| 02-C2 | `CellQuery.saturation_threshold` | A | Default 100, filled by `jobs` from `GridOptions.saturation_threshold`; interim setting `maps_saturation_min_results` dropped |
| 02-C3 | `ParseResult.raw_count` | A | `int = 0`; drives the short-page stop rule |
| 02-C4 | `source` keyword on parser methods; `PlaceSource.SEARCH_XHR` | A | Parser stamps the origin it is told; branch N uses `SEARCH_XHR` |
| 02-C5 | Limiter/breaker ownership clarification | A | Merged with 06 A4.1 into 01 §6: `jobs` does gate → `allow` → `acquire` for the first request of a `collect`/`enrich` call and records exactly one breaker outcome per call against `block.target`; collectors acquire the limiter for every further request and never touch the breaker |
| 02-C6 | `DetailResult.warnings`, `CollectResult.fallback_hits` (= 06-CR6) | A | Plus `DetailResult.fallback_hits`; all default empty |
| 02-C7 | `PlaceIds.kg_id` | R | Conditional on S1 needing the feature id for the preview request; S1 did not test the preview endpoint. Reopen with that spike |
| 02-C8 | `CellQuery.language` pinned to `en`; `DetailResult.place.source` = last filling payload | A | Stated in 01 §6 |
| 02-S | `maps_*` settings | AM | Accepted with: `maps_saturation_min_results` and `maps_limited_view_auto_headed` dropped; `maps_browser_mode` per S2; `maps_fast_user_agent` added (S4) |

## 4. Requests from 03-coverage-scoring

| # | Request | Verdict | Reason |
|---|---|---|---|
| 03-CCR-1 | `GeoArea.radius_m` | A | Needed by the planner and `is_in_area` |
| 03-CCR-2 | `distance_from_center_m`, `is_in_area` | A | Listed in 01 §4.3; injected into `jobs` as callables like `haversine_m`. Also answers 06-CR15b |
| 03-CCR-3 | `GridPlanner.can_split`; split rule | A | Split = no block ∧ saturated ∧ `can_split` ∧ per-(job, keyword) budget |
| 03-CCR-4 | `finish_cell(..., truncated_reason)`, `Progress.cells_truncated` (vs 06-CR16 `cells_capped`) | AM | One name, `cells_truncated`; reason is a new enum `TruncationReason` (`MAX_DEPTH, MIN_CELL_SIZE, MAX_CELLS`) instead of free text; also in `JobCounts` and `CellRecord` |
| 03-CCR-5 | `GeocoderUnavailable` | A | See X13 |
| 03-CCR-6 | `GeocodeCache` port (vs 05 `GeocodeCacheRepo`) | AM | One port named `GeocodeCache` (`get(key, max_age_s)`, `put(key, area)`), implemented by `storage` |
| 03-CCR-7 | `ScoreProfile`, `ScoreProfileRepo`, `Scorer.profile_names()` | AM | Accepted, plus `Scorer.with_custom(profiles) -> Scorer` on the port so `jobs` can load custom profiles without importing `scoring`. `ScoreProfileRepo` is stored on `app_setting` |
| 03-CCR-8 | `GridOptions` ranges | AM | `initial_cell_km` 0.2..50, `max_depth` 0..8, `max_cells` 1..5000, `saturation_threshold` 1..**200** (S1) |
| 03-CCR-9 | `add_cells` preserves order | A | Stated in 01 §6 step 1 |
| 03-OPEN | Cell budget per (job, keyword) | A | Confirmed by 06-CR15a |
| 03-S | `nominatim_*`, `geocode_cache_ttl_s`, `coverage_*`, `est_*` | A | Ranges typed as `FloatRange` / `IntRange`, per-mode seconds as `EnrichSeconds` |

## 5. Requests from 04-enrich

| # | Request | Verdict | Reason |
|---|---|---|---|
| 04-CCR-1 | `FetchResult.headers` | A | Default `()` |
| 04-CCR-2 | `MailCheckApplier` port (vs 05-CR4 `apply_mail_check`) | A | Unified: verification is folded into the profile in memory by `MailCheckApplier.apply`, then saved with `WebsiteRepo.save` once. One owner of the flag rule (04 §11.3); 06 A4.7 delegates to it |
| 04-CCR-3 | `DomainNamer` (vs 06-CR7 `WebsiteClassifier`) | AM | One port `WebsiteClassifier` (enrich, pure) with `classify(url)` and `registrable_domain(url_or_host)` |
| 04-CCR-4 | Failed-profile TTL, mismatch cache rule | AM | See X10, X11 |
| 04-CCR-5 | `ContactFlag.LISTING_MATCH` | A | Cheap and shown in exports' contacts JSON |
| 04-OPEN | robots.txt | AM | See X12 |
| 04-Verify | `sni_hostname` through a proxy tunnel | A | Stays an implementation test in 04 (fail closed); no contract change |
| 04-S | Enrich settings | AM | Accepted; `website_cache_ttl_failed_s` renamed `website_failure_ttl_s`; `crawl_respect_robots` added |

## 6. Requests from 05-storage

| # | Request | Verdict | Reason |
|---|---|---|---|
| 05-CR1 | `upsert(..., *, website_domain)` | A | Caller computes it with `WebsiteClassifier.registrable_domain` |
| 05-CR2 | `LeadSort`, final `LeadFilter` / `PageRequest` / `Page[T]` | A | As 05 §8.1, validators included |
| 05-CR3 | `list_cells`, `count_cells`, `requeue_cells` | AM | `list_cells` + `CellRecord` accepted; `count_cells` merged into `get_counts` (06-CR4); `requeue_cells` rejected (superseded by `prepare_resume`) |
| 05-CR4 | `WebsiteRepo.apply_mail_check` | R | Superseded by `MailCheckApplier` + `save` (04-CCR-2); `save` already keeps stored MX flags across re-crawls |
| 05-CR5 | New ports | AM | Phase 1: `ScoreRepo` (A, wins over 06-CR8), `GeocodeCache` (AM, renamed), `HealthRepo` (AM, 06-CR10 shape replaces 05 `BreakerStore`/`HealthRepo`), `ExportRepo` (A, 07-CR1 shape), `MaintenanceRepo` (AM, `sweep` returns `SweepResult` with the expired export paths 07 needs), `ScoreProfileRepo` (A, 03-CCR-7). `MxCacheRepo` R (04 §9 keeps the MX cache in memory). `RateStore` R for v1 (06 D5: process-local limiter; B2 names the multi-process path). `UserRepo`, `SessionRepo`, `AuditRepo`, `SettingsRepo`, `ProxyRepo`, outreach repos D (08/10 own them) |
| 05-CR6 | Clarifications | AM | `set_status` is replaced by `transition` (06-CR1); `CANCELLED` without a reason stores `StopReason.CANCELLED`; `finish_cell(PENDING)` = release; `changed_fields` names per 05 §4; `LeadView.score` profile rule per 05 §8.1 |
| 05-N1 | 02 fills `cid` from `data_id` | A | S7 |
| 05-N2 | 03 scores job-independent | A | Already true (03 B0) |
| 05-N3 | 06 adds children before `finish_cell(SPLIT)` | A | In 01 §6 |
| 05-N4 | One orchestrator per job | A | 06 dedup key `run_job:<id>` plus the CLI worker-alive check |
| 05-S | `db_*`, `lead_count_cap`, `website_failure_ttl_s`, `retired_contact_retention_days`, `audit_retention_days`, `secret_key_previous` | A | |

## 7. Requests from 06-jobs-reliability

| # | Request | Verdict | Reason |
|---|---|---|---|
| 06-CR1 | `JobRepo.transition` CAS | AM | Replaces `set_status`. Returns `False` when the status is not in `expected`; legal pairs are the 05 §6.1 table with resume going to `PENDING` only through `prepare_resume` |
| 06-CR2 | `prepare_resume` | A | |
| 06-CR3 | `list_unfinished` includes `PENDING` | A | |
| 06-CR4 | `JobCounts` / `get_counts` (vs 05-CR3 `count_cells`) | AM | One method; `JobCounts` also carries `cells_truncated` |
| 06-CR5 | `Job.area`, `set_area` | A | |
| 06-CR6 | `fallback_hits` on results (= 02-C6) | A | |
| 06-CR7 | `WebsiteClassifier` (vs 04-CCR-3) | AM | See 04-CCR-3 |
| 06-CR8 | `BusinessRepo.save_scores` (vs 05 `ScoreRepo`) | R | `ScoreRepo.save_many` keeps `BusinessRepo` about businesses; scores are per profile in their own table |
| 06-CR9 | `list_detail_candidates`, `mark_detail_checked` | A | 05 adds `business.detail_checked_at` |
| 06-CR10 | `HealthRepo` + `BreakerRecord`, `CanaryRun`, `DriftSample`, `BlockEvent` | AM | Accepted with enums `CanaryMode`, `CanaryOutcome`, `DriftSource`; 05 tables follow these models |
| 06-CR11 | `JobSignal`, `JobSignals` | AM | `type` is an enum `JobSignalType` (`PROGRESS, CELL, BLOCK, STATUS`) |
| 06-CR12 | `BrowserLifecycle` | A | |
| 06-CR13 | `QueueStats`, `TaskQueue.stats()` | A | |
| 06-CR14 | `LeadFilter` with `job_id`, `in_area`, `website_kind`; distance order | AM | Fields exist (05 §8.1); callers pass `sort=LeadSort.DISTANCE` explicitly, there is no implicit order |
| 06-CR15a | `max_cells` per (job, keyword) | A | |
| 06-CR15b | `in_area` rule | A | `coverage.is_in_area` (03-CCR-2) |
| 06-CR15c | `SiteCrawler` has no `detect_tech` | AM | No parameter: the crawler always detects (costless). With `JobSpec.detect_tech=False` the enrich stage saves the profile with `tech=None`, so the job never writes tech; storage keeps any earlier snapshot |
| 06-CR15d | `WebsiteProfile` records its `EnrichMode` | A | Required field `enrich_mode` (never `OFF`); a cached profile is reused only when its mode is at least as deep as the job's |
| 06-CR16 | `Progress.cells_capped` | AM | Named `cells_truncated` (03-CCR-4) |
| 06-C1 | Tables for 05 (`task_queue`, `block_event`, `worker_heartbeat`, `job.area`) | A | Listed in 05 §2.12 |
| 06-S | Settings | AM | Accepted; `website_error_ttl_s` → `website_failure_ttl_s`; `canary_center` typed `GeoPoint`; `canary_min_fill` typed `CanaryFill(critical, important)` |

## 8. Requests from 07-export-cli

| # | Request | Verdict | Reason |
|---|---|---|---|
| 07-CR1 | `ExportFile`, `ExportStatus`, `ExportId`, `sha256`, `ExportRepo` methods | A | Needed by the Phase 1 `run_export` handler (07 §6.2) |
| 07-CR2 | `ranked_contacts` / `best_contact` in the domain | AM | Pure functions in `leadatlas.domain.selection` (functions, not models); export and scoring use them |
| 07-CR3 | `SafeFetcher.post`, `check_target` | D | Webhooks are Phase 2 |
| 07-CR4 | Webhook models and repo | D | Phase 2 |
| 07-CR5 | `JobSpec.country_code` (= 09 C-1) | A | Hint for radius/bbox jobs; conflicts with `CityLocation.country_code` are rejected; the effective country is `area.country_code`, else `spec.country_code` |
| 07-CR6 | `TaskQueue.enqueue(..., delay_s)` | A | Cheap (06 queue already has `run_at`); registering the webhook tasks stays Phase 2 |
| 07-CR7 | `JobRunner` + worker-alive check for the CLI; export cleanup in the maintenance loop | A | No domain change; the alive check reads `HealthRepo.last_worker_seen()`; 06 A9 updated |
| 07-S | Settings | AM | `export_dir`, `export_ttl_s`, `export_batch_rows`, `export_csv_excel_text`, `cli_embedded_worker`, `cli_progress_interval_s` accepted; `webhook_*` D (Phase 2) |

## 9. Out of scope (Phase 2/3), recorded for completeness

09 (frontend) and 10 (outreach) requests, 08-CR1..6 and the `/stats`, `/geocode`, `/leads/points` endpoints are not part of the Phase 1 contract. 09 C-1 is accepted through 07-CR5.

## 10. Most consequential decisions

1. Saturation rule S1 and `fast_max_pages` 10: coverage of dense cities depends on it.
2. Google only through headed Chrome (S2), honest installed-Chrome UA for the fast transport (S4).
3. `JobRepo.transition` + `prepare_resume` replace `set_status` (one CAS model for all job state changes).
4. One `WebsiteClassifier` and one `website_failure_ttl_s` freshness rule (X10) for cache keys and reuse.
5. `MailCheckApplier` + single `save` instead of a storage-side flag update.
6. `ScoreRepo` (not `save_scores`) and `Scorer.with_custom` for custom profiles.
7. `HealthRepo` in the 06 shape replaces 05's breaker/rate stores; the rate limiter stays process-local.
8. Nullable-default rule X1 applied to every model.
9. robots.txt respected by default (X12).
10. `cells_truncated` + `TruncationReason`: truncated coverage is never silent.

## 11. Still open (does not block the contract)

- `cli`: `leadatlas user create` / `set-password` need `User` and `UserRepo`, which 08 owns (Phase 2). Until 08's contract lands these two commands cannot be implemented.
- `maps`: the preview-place request (detail strategy P) and the place-page payload were not captured in Phase 0; strategy P stays UNVERIFIED and 02-C7 may come back.
- `storage`/`tests`: in-memory `BusinessRepo`, `JobRepo`, `WebsiteRepo` fakes and the shared repository contract suite (11 §4.1) were not written in Phase 0; they belong to the storage task.

## Wave 1 integration decisions (lead)
- W1-1 (T1.5 CR1): Proxy.label format = `scheme://host:port` + ` (auth)` when credentials exist + ` #n` for duplicates. Domain validator (no `@`) stays. 06 B4 is amended by this note.
- W1-2 (T1.5 CR2): HealthRepo.delete_breakers_idle_since deletes only when greatest(updated_at, open_until) < before. Sent to T1.6.
- W1-3 (T1.5 CR3): HealthService takes a `db_ping` callable; no new port in v1.
- W1-4: canary task name `run_canary`, payload {"mode": "fast"|"browser"}, dedup key `run_canary:<mode>`; jobs must reuse reliability.TASK_RUN_CANARY.
- W1-5 (T1.2): radius bbox uses the haversine sphere (R·π/180 m/deg) + 0.5% outward margin; golden A1.1 updated by T1.2. 03 A1.1 amended by this note.
- W1-6 (T1.2): needs_website realistic max = 95 accepted.
- W1-7: deps added — httpx (BSD-3-Clause).
- W1-8: A1.1 golden radius box (23.8103,90.4125,5000m) edges µ°: 23765109, 90363088, 23855491, 90461912. Near-pole (>~81°) 200 km radius exceeds area limit — accepted.
- W1-9 (T1.1): maps file names paths.py / parser_*.py accepted (02 §10 amended). address.full order 39 → 18 → lines accepted. Scanned URL fields refuse bare domains. SearchPb has no language slot. PreviewPb deferred. Lead exports GooglePlaceParser, PATH_TABLE from maps/__init__.py at integration.
- W1-10: coverage may import structlog (11 §3 logging rule wins over 03 A10 import list).
- W1-11 (T1.3): proxied HTTPS cannot pin SNI through httpcore CONNECT → fails closed (ssl: proxy tunnel cannot verify hostname); site_fetch_use_proxy=true is HTTP-only in v1. Accepted.
- W1-12 (T1.3): crawler parse is bounded (2.2M chars, 60k tags, depth 256). T1.4's selectolax parse_page must be called only on size/tag-capped input; PageAnalyzer production adapter written at integration. registrable_domain lives only in enrich/fetch/urls.py; extract/suffix.py to alias it.
- W1-13 (T1.6): storage SQL variant UNVERIFIED until `make test-db` passes on PostgreSQL; do not merge before then.
- W1-14 (T1.4): sub-package layout enrich/{extract,rank,verify,tech}/ accepted (04 §12 amended). MailCheckApplier lives in verify/mail_checks.py. R1 repair: drop a glued capitalised label that follows a public suffix ("…com.Phone").
- W1-15 (T1.4): parse_page caps DOM depth 1024 / 200k tags via linear prescan; crawler calls extractors via asyncio.to_thread.
- W1-16: dependency additions to list in docs/DEPENDENCIES.md at integration: phonenumbers (Apache-2.0), dnspython (ISC), selectolax (MIT), tldextract (BSD-3; PSL snapshot MPL-2.0), idna (BSD-3), playwright (Apache-2.0), charset-normalizer (MIT), sqlalchemy/asyncpg/alembic/cryptography (T1.6).
- W1-17 (T1.3 review): renderer must abort all WebSockets and must not let Chrome follow redirects unvalidated; fetcher must refuse stacked/unknown Content-Encoding and decompress with a hard max_length; transport-level robots failures are recorded as the seed variant's outcome; robots redirect-loop/downgrade = unavailable (allow all).
- W2-1 (T2.3): bootstrap must export open_cli_runtime / open_schema_tools / open_diagnostics (async context managers taking Settings) and register the run_export handler + maintenance cleanup_files call. cli import-linter contract added (cli reaches pipeline only through bootstrap). typer, openpyxl added (MIT).
- W2-2 (T2.2 review): queue writes (complete/fail/release) are fenced by locked_by AND status='running'; heartbeat loss measured from last successful renewal; lost-lease handler skips reset_running_cells; scoring always runs after non-cancel stops; max_results reserved atomically; drift recorded in finally.
- W2-3 (T2.3 review): schema-behind-head → exit 69 + "leadatlas db migrate" hint; export --all defaults in_area=true; part files 0600 O_EXCL|O_NOFOLLOW with per-attempt names.
- W2-4 (T2.1 review): limited view = warning only (no relaunch; supersedes the W2 brief); unknown-language consent = CONSENT_WALL (02 §7 step 1 fallback omitted deliberately); text block markers apply only to non-Maps documents or title//sorry/; a failed empty-guard control latches EMPTY_ANOMALY until a control passes; budget exhaustion is never saturated.

## Integration decisions (lead), 2026-11-28
- I-1 (T2.1 review fixes, contract change): setting `maps_detail_preview_enabled: bool = False` added to the maps settings group (01 §7.2). It controls detail strategy P (the lightweight detail preview), which stays off because it is unverified.
- I-2: `SchemaNotCurrentError` is a new `LeadAtlasError` subtype in `leadatlas.domain.errors`. The composition root raises it (instead of storage's `ConfigError`) when the database schema is behind the migration head; the CLI maps it to exit 69 with the hint `leadatlas db migrate`; `cli.runtime` imports it from the domain, because the composition root must not import `cli`. Storage's hint text is corrected from `leadatlas db upgrade` to `leadatlas db migrate`.
- I-3 (open): `TASK_RUN_EXPORT` is currently defined twice with the same value, in `export/files.py` and `jobs/tasks.py`; the composition root uses the `jobs` one. The duplicate is to be removed by a contract change request.
- I-4 (contract change, lead-approved): `LeadFilter.in_area` no longer requires `job_id`. Without `job_id`, `in_area=True` selects leads that are in area for at least one job they are linked to (`EXISTS` over `job_result` for that business with that `in_area` value); `in_area=False` selects leads that are out of area in every job they are linked to. With `job_id` the behaviour is unchanged. `sort = DISTANCE` still requires `job_id`. Without `job_id` the view columns `LeadView.in_area` and `distance_m` stay `None`. Reason: 07 says the default export filter is `in_area = true` and W2-3 says `export --all` defaults to `in_area=true`, but `--all` has no job; the old validator made that impossible, so `--all` exported everything with a notice. Result: `leadatlas export --all` passes `in_area=True` unless `--include-out-of-area` is given. 05 §8.1 and the `LeadFilter` comment in 01 are amended.
- I-5 (licence): MIT-0 is accepted (today only cffi, transitive via cryptography). Reason: MIT-0 is the MIT licence without the attribution requirement; the licence rule exists to keep copyleft licences (GPL, AGPL) out of the project, and MIT-0 is exactly as permissive as MIT.
- I-6: 04 §12 file table rewritten to the real layout. Enrich has seven sub-packages: crawl, extract, fetch, rank, render, tech, verify (T1.3 owns fetch, render and crawl; T1.4 owns extract, rank, verify and tech, per W1-14 and the ownership rows T1.3 and T1.4 in 12 §2). The flat-file rows are removed. The data lists live in `crawl/data/` and `extract/data/`. Reason: code and spec are never left apart (00).
- I-7: 05 §2.1 and §8.4: the business-name index expression is `lower(name COLLATE "C")`, as implemented in `tables/business.py`, migration 0001 and `lead_query.py`. Reason: recorded here because no earlier entry states it.
- I-8 (contract change in `domain/settings`): `Settings` reads a `.env` file in the working directory as lower-priority values; environment variables override it. Reason: the README and the missing-setting message already told users to use `.env`, but nothing read it. 01 §7 states the source of settings.
