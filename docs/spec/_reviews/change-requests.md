# Contract change requests (collected)

**Phase 1 requests are resolved in [decisions-phase1.md](decisions-phase1.md) and merged into 01-contracts.md.** Phase 2/3 entries (08, 09, 10) are still pending.

## From 02-maps.md
- C1: add BlockKind.TIMEOUT, BlockKind.CONNECTION (interim HTTP_5XX + detail "transport:…").
- C2: CellQuery.saturation_threshold: int = 100 from GridOptions.
- C3: ParseResult.raw_count: int.
- C4: optional `source: PlaceSource | None` kw on parser methods; add PlaceSource.SEARCH_XHR.
- C5: clarify §6: orchestrator acquires limiter for first request only; collectors acquire for further requests; breaker failures recorded against block.target.
- C6: DetailResult.warnings; CollectResult.fallback_hits.
- C7 (if spike S1 needs it): PlaceIds.kg_id.
- C8: CellQuery.language pinned "en" in v1; DetailResult.place.source = last payload that filled a field.
- Settings: maps_* family (see 02-maps.md, MapsTuning).

## From 03-coverage-scoring.md
- CCR-1: GeoArea.radius_m: int | None.
- CCR-2: pure fns distance_from_center_m(area, point), is_in_area(area, point, *, strict_clip).
- CCR-3: GridPlanner.can_split(cell, options); §6 split = saturated and can_split and budget.
- CCR-4: JobRepo.finish_cell(..., truncated_reason); Progress.cells_truncated.
- CCR-5: error GeocoderUnavailable.
- CCR-6: port GeocodeCache(get, put).
- CCR-7: model ScoreProfile, port ScoreProfileRepo, Scorer.profile_names().
- CCR-8: GridOptions ranges (initial_cell_km 0.2..50, max_depth 0..8, max_cells 1..5000, saturation_threshold 1..120).
- CCR-9: add_cells preserves order; claim_next_cell follows it.
- OPEN: cell budget is per (job, keyword) — confirm against 06.
- Settings: nominatim_*, geocode_cache_ttl_s, coverage_*, est_* (see 03).

## From 05-storage.md
- CR-1: BusinessRepo.upsert(..., *, website_domain: str | None = None).
- CR-2: LeadSort enum; LeadFilter/PageRequest/Page[T] per 05 §8.1 (sort+descending inside LeadFilter).
- CR-3: JobRepo.list_cells, count_cells, requeue_cells.
- CR-4: WebsiteRepo.apply_mail_check(domain, outcome, host).
- CR-5: new ports ScoreRepo, GeocodeCacheRepo (=03 CCR-6), MxCacheRepo, BreakerStore, RateStore, HealthRepo, UserRepo, SessionRepo, AuditRepo, ExportRepo, SettingsRepo, ProxyRepo, MaintenanceRepo, outreach repos.
- CR-6: set_status(CANCELLED) w/o reason stores StopReason.CANCELLED; finish_cell(PENDING)=release; changed_fields names per §4.
- Notes: 02 fill cid from data_id; 03 scores job-independent (already); 04/06 decide where `mismatch` lives (per listing vs per domain) — OPEN; 06 add_cells(children) before finish_cell(SPLIT); one orchestrator per job.
- Settings: db_*, lead_count_cap, website_failure_ttl_s, retired_contact_retention_days, audit_retention_days, secret_key_previous.
- Deps: sqlalchemy[asyncio], asyncpg, alembic, cryptography, argon2-cffi.

## From 06-jobs-reliability.md (NOT yet cross-read against 02-05/07/10)
- CR-1 JobRepo.transition CAS; CR-2 prepare_resume; CR-3 list_unfinished includes PENDING; CR-4 JobCounts/get_counts (overlaps 05 CR-3 count_cells); CR-5 Job.area + set_area.
- CR-6 fallback_hits on CollectResult/DetailResult (= 02 C6).
- CR-7 WebsiteClassifier port; CR-8 BusinessRepo.save_scores (vs 05 ScoreRepo — pick one); CR-9 list_detail_candidates/mark_detail_checked.
- CR-10 HealthRepo + models; CR-11 JobSignals port; CR-12 BrowserLifecycle port; CR-13 TaskQueue.stats.
- CR-14 LeadFilter job_id/in_area/website_kind (check vs 05 §8.1).
- CR-15: max_cells per (job, keyword) — CONFIRMS 03 assumption; in_area unknown location → True (matches 03); SiteCrawler needs detect_tech; WebsiteProfile must record EnrichMode (cache reuse rule).
- CR-16 Progress.cells_capped (vs 03 CCR-4 cells_truncated — unify).
- 05 needs: task_queue, block_event, worker_heartbeat tables; job.area column.
- Compose: worker stop_grace_period 30s.
- Settings: queue_*, job_concurrency, aux_task_concurrency, progress/cancel/stop_*, block_max_wait_s, error_budget_*, sse_*, breaker_*, proxy_*, canary_*, drift_*, log_level.

## From foundation build (T0.1/T0.2) — contract ambiguities to settle
- §1 vs §3.2/3.4: dict fields implemented as Mapping→FrozenMap (immutable). Adopt in 01.
- Nullable fields without defaults were made REQUIRED. 01 must state defaults explicitly (proposal: all `X | None` fields default None except where noted).
- CheckOutcome: only "not succeeded ⇒ valid/exists None" enforced.
- PageDoc.page_kind → make an enum.
- Language code ^[a-z]{2}$ rejects zh-CN etc.; decide (maps pins en in v1, so OK for now).
- Settings names added: google_search_jitter_s, breaker_cooldown_max_multiplier, crawl_deep_max_depth, crawl_budget_s(CrawlBudget), google_detail_jitter_ms(IntRange).
- ports/ is a package (4 files); models/query.py holds PROVISIONAL LeadFilter/PageRequest/Page → align with 05 §8.1.
- TaskQueue dedup semantics unspecified (06 defines).

## From Phase 0 spikes (S1/S2/S3) — DECISIONS that override spec drafts
- S2: scroll pagination returns full records: GET /search?tbm=map ... pb offset `8i<n>`, size `7i20`; records at root[64][i][1]; same 260-elem layout as embedded state APP_INITIALIZATION_STATE[3].tg[2]. → 02 `maps_scroll_data_source=network` confirmed. ghostmap claim false.
- S1: browserless replay WORKS with plain httpx, no cookies, no bgkey/psi/ech. Required: pb block 24 (records) and 34 (moves records to root[64]). Centre in 4.1.3/4.1.2; camera distance 4.1.1 = f(lat, zoom). End = short page then empty root[64]. Austin coffee shop = 145 results (cap >120!).
- S1: httpx default UA → limited view. A normal Chrome UA string → full data. DECISION: fast transport sends ordinary browser headers incl. a standard Chrome UA (no TLS impersonation, no cookies). Experiment flags in block 12 drift → canary required.
- S3: headless real Chrome → limited view (0/20 review counts, today-only hours). Headed off-screen → full. DECISION: browser mode = headed (off-screen on desktop; Xvfb on server). Never rewrite UA. → 02 default `maps_browser_mode` must change from headless to headed_offscreen. 04 renderer for websites may stay headless (not Google).
- Paths FAILED: 34.1, 34.4.4, 88.0 (as status), 183.2.2.0, 171.0, root[0][1][i][14]. Partly: 166 (City, Region, Country), 183.1.5 (missing BD), 32.1.1, 46, 75. CID not in search records → cid = int(data_id.split(":")[1], 16) (verified 1 record — test more). Website 7.0 direct in full view.
- Saturation threshold: per-search cap observed 145, not ~120 → revisit 03 saturation_threshold 100 and 02 saturation rule (likely keep 100 as "near cap" trigger; make "natural end" detection primary in fast mode since empty root[64] is a clear end signal).

## From 04-enrich.md
- CCR-1 FetchResult.headers; CCR-2 MailCheckApplier port + pipeline step 4 apply/re-save (overlaps 05 CR-4 apply_mail_check — unify); CCR-3 DomainNamer port (overlaps 06 CR-7 WebsiteClassifier — unify); CCR-4 failed-profile TTL + mismatch cache rule (resolves OPEN mismatch question: mismatch per listing, not reused across listings with different name); CCR-5 ContactFlag.LISTING_MATCH.
- OPEN for owner: robots.txt in v1? (default proposal: respect robots.txt Disallow for our UA — decide).
- Verify: httpx sni_hostname on proxy tunnel; fail closed.
- Settings: site_user_agent, site_fetch_use_proxy, fetch_allowed_ports, dns_*, mx_cache_*, crawl_site_parallel, crawl_max_consecutive_failures, crawl_blind_probes, render_*, contacts_max_per_kind, socials_max_per_platform, website_cache_ttl_failed_s.

## From 09-frontend.md (Phase 2)
- C-1 JobSpec.country_code: str | None.
- Endpoints: GET /stats/summary, POST /geocode, GET /scoring/profiles, GET /leads/points (truncated flag), GET /exports, GET /health/blocks.
- 08 to confirm: CSRF double-submit leadatlas_csrf + X-CSRF-Token; /auth/me shape; JobCellView; /jobs?status=; contacts ordering; masked proxy round-trip; 422 details shape; LeadFilter as query params; ExportFile view; SSE headers; stable operationIds.
- react-leaflet EXCLUDED (Hippocratic licence). Plain Leaflet + supercluster.
- make openapi → frontend/openapi.json. FE settings LEADATLAS_API_ORIGIN, TILE_URL, TILE_ATTRIBUTION, MAP_START, DEFAULT_LOCALE.

## From 10-outreach.md (Phase 3) — see 10 §13 for full list
- domain: outreach IDs/enums/models/ports (SecretBox, *Repo). 05: append-only send_log table, column deltas per 10 §13.2. 06: outreach.campaign_tick in maintenance loop. 08: public unsubscribe endpoints + campaign preview/preflight/pause/resume/recipients, suppressions export.

## From 07-export-cli.md (Phase 1) — cite as 07-CRn
- 07-CR1 ExportFile model + ExportStatus; sha256; ExportRepo.set_ready/count_active/list_stale_running.
- 07-CR2 move ranked_contacts/best_contact into domain.models.
- 07-CR3 SafeFetcher.post + check_target (webhooks, Phase 2).
- 07-CR4 Webhook/WebhookDelivery/WebhookRepo (Phase 2).
- 07-CR5 JobSpec.country_code (= 09 C-1).
- 07-CR6 TaskQueue.enqueue(..., delay_s).
- 07-CR7 JobRunner + worker-alive check usable from CLI; export cleanup in maintenance loop.
- Settings: export_dir, export_ttl_s, export_batch_rows, export_csv_excel_text, webhook_*, cli_embedded_worker, cli_progress_interval_s.

## From 08-api.md (Phase 2) — cite as 08-CRn
- CR1 UserRepo login failure/success; CR2 recover_on_start for api role; CR3 /health split (public status only); CR4 ErrorCode list in 01 §8; CR5 endpoints /exports, /auth/password, PATCH /users/{id}, /settings/webhooks*; CR6 settings (bind_port, allowed_hosts, session_*, login_*, max_body_bytes, sse_max_*, api_docs_enabled, cors_origins default ["http://localhost:3000"]).
- Proxy settings change requires worker restart (restart_required flag).
