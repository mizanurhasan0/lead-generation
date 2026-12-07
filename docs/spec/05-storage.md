# 05. Storage

Module: `backend/src/leadatlas/storage/`. PostgreSQL 16+, SQLAlchemy 2 (async, `asyncpg`), Alembic. Implements the repository ports of [01-contracts.md](01-contracts.md) section 4.6 and defines the types that section defers here (`LeadFilter`, `LeadSort`, `PageRequest`, `Page[T]`, section 8). Where this file relied on a contract change it says "(CR-n)"; all are resolved in 01 (section 17, [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md)).

## 1. Design decisions

| Topic | Decision | Reason |
|---|---|---|
| Emails, domains | Plain `text`, lower-cased by the mapper, guarded by `CHECK (col = lower(col))`. No `citext` | No extension type to register with asyncpg, plain btree indexes, one place (the mapper) owns normalisation |
| Enums | `text` plus a `CHECK (col IN (...))` generated from the `StrEnum` values | Adding a value is one migration that swaps a check; no `ALTER TYPE` |
| Categories | Array columns on `business` (`categories`, `categories_lc`), no `business_category` table | Always read with the business, small, set-union is one expression, `@>` is served by GIN, and `LeadView` needs no extra join |
| Business to website | `business.website_domain` (text, **not** a foreign key) joined to `website.domain`. No link table | The business row is written during collection, before any crawl creates the `website` row. Many businesses share one domain naturally |
| Geography | `lat`, `lng` as `double precision`. No PostGIS. Bounding-box filter is `lat BETWEEN a AND b AND lng BETWEEN c AND d` on a btree `(lat, lng)` index | Only rectangle filters and stored distances are needed. Distance is computed by `coverage.haversine_m` and stored in `job_result` |
| Extensions | `pg_trgm` only (text search). `gen_random_uuid()` is built in | Ships with the standard image |
| Primary keys | `uuid`, server default `gen_random_uuid()` | Matches the `NewType` ids; inserts can return the id |
| Time | Every timestamp is a bind parameter from the injected `Clock` or from the model (`Place.fetched_at`, `WebsiteProfile.crawled_at`). No `now()` in queries and no time defaults in DDL | Deterministic tests; contract rule on injected time |
| ORM style | Declarative typed table classes used with Core-style `select` / `insert` / `update`. **No `relationship()`** anywhere | No lazy loading, so N+1 cannot happen by accident |
| User table name | `app_user` (`user` is reserved in SQL) | No quoting |
| Rate state | A small `rate_state` table exists for the three fixed targets; `site:*` limits stay in memory | Lets several worker processes share one Google budget (use is decided in 06) |

Column conventions: `timestamptz` everywhere, UTC session time zone; text length caps are applied by the mapper, not by DDL (name 300, description 5 000, URLs 2 048, error text 1 000, other text 500; longer input is truncated); optional text that is empty or whitespace becomes `NULL`; `0`, `0.0` and `false` are values and are never treated as missing.

## 2. Schema

"Null" means the column is nullable. Every enum-typed column has the generated `IN (...)` check even when not repeated below. Index tables name the query each index serves.

### 2.1 `business`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | uuid | no | `gen_random_uuid()` | PK, `BusinessId` |
| `place_id`, `cid`, `data_id` | text | yes | | Current Google ids (section 3) |
| `prior_ids` | text[] | no | `'{}'` | Retired id keys (`pid:…`, `cid:…`, `did:…`), newest last, at most 20 |
| `fingerprint` | text | yes | | `1:<sha256 hex>`, section 3.2 |
| `name` | text | no | | CHECK `name <> ''` |
| `primary_category` | text | yes | | |
| `categories` | text[] | no | `'{}'` | Display spelling, union-merged |
| `categories_lc` | text[] | no | `'{}'` | Lower-cased distinct `categories` plus `primary_category`; written by the mapper |
| `address_full`, `street`, `city`, `postal_code`, `region` | text | yes | | |
| `country_code` | text | yes | | CHECK `country_code ~ '^[A-Z]{2}$'` |
| `lat`, `lng` | double precision | yes | | CHECK both null or both set, `lat` in ±90, `lng` in ±180 |
| `phone_raw` | text | yes | | As shown by Google |
| `phone_e164`, `phone_national`, `phone_region`, `phone_line_type` | text | yes | | From `PhoneNumber`. CHECK all five phone columns (with `phone_valid`) null together or set together |
| `phone_valid` | boolean | yes | | |
| `website_url` | text | yes | | |
| `website_kind` | text | no | `'none'` | `WebsiteKind` |
| `website_domain` | text | yes | | Registrable domain, lower case, no `www.`. CHECK `website_domain IS NULL OR website_kind = 'site'`; CHECK lower |
| `rating` | double precision | yes | | CHECK 0..5 |
| `review_count` | integer | yes | | CHECK `>= 0` |
| `price_level`, `status_text`, `plus_code`, `timezone`, `description` | text | yes | | |
| `maps_url`, `reservation_url`, `order_url`, `menu_url`, `thumbnail_url` | text | yes | | |
| `hours` | jsonb | yes | | `{"monday": ["9 AM–5 PM"], …}`; `NULL` = unknown, `{}` = known empty |
| `attributes` | jsonb | no | `'{}'` | `{group: [option, …]}` |
| `last_source` | text | no | | `PlaceSource` of the freshest observation |
| `seen_count` | integer | no | `1` | Number of upserts that touched the row |
| `detail_checked_at` | timestamptz | yes | | Last clean detail call (`mark_detail_checked`, 06 CR-9) |
| `first_seen_at`, `last_seen_at` | timestamptz | no | | CHECK `first_seen_at <= last_seen_at` |
| `updated_at` | timestamptz | no | | Last time a content field changed |
| `search_text` | text | no | generated | `GENERATED ALWAYS AS (lower(name || ' ' || coalesce(address_full,'') || ' ' || coalesce(primary_category,''))) STORED` |

| Index | Definition | Serves |
|---|---|---|
| `uq_business_place_id` | UNIQUE `(place_id) WHERE place_id IS NOT NULL` | Identity lookup and enforcement |
| `uq_business_cid` | UNIQUE `(cid) WHERE cid IS NOT NULL` | Same |
| `uq_business_data_id` | UNIQUE `(data_id) WHERE data_id IS NOT NULL` | Same |
| `uq_business_fingerprint_idless` | UNIQUE `(fingerprint) WHERE place_id IS NULL AND cid IS NULL AND data_id IS NULL` | Uniqueness of rows that have no Google id |
| `ix_business_fingerprint` | `(fingerprint) WHERE fingerprint IS NOT NULL` | Fingerprint bridge lookup |
| `ix_business_prior_ids` | GIN `(prior_ids)` | Lookup by a retired id (`&&`) |
| `ix_business_last_seen` | `(last_seen_at, id)` | Default sort; `seen_after` |
| `ix_business_rating_sort` | `((COALESCE(rating, -1)), id)` | Sort by rating; `min_rating` |
| `ix_business_reviews_sort` | `((COALESCE(review_count, -1)), id)` | Sort by review count; `min_reviews` |
| `ix_business_name_sort` | `((lower(name COLLATE "C")), id)` | Sort by name |
| `ix_business_country_city` | `(country_code, (lower(city)))` | `country`, `city` filters |
| `ix_business_categories_lc` | GIN `(categories_lc)` | `category` filter (`@>`) |
| `ix_business_search_trgm` | GIN `(search_text gin_trgm_ops)` | Text query (`LIKE '%q%'`) |
| `ix_business_lat_lng` | `(lat, lng)` | `bbox` filter, map viewport |
| `ix_business_website_domain` | `(website_domain) WHERE website_domain IS NOT NULL` | Join from `website`; orphan check on purge |

### 2.2 `business_merge`

Records a row merge (section 3.4) so an old id still resolves.

| Column | Type | Null | Notes |
|---|---|---|---|
| `old_id` | uuid | no | PK. The deleted business id (no FK) |
| `new_id` | uuid | no | FK `business.id` ON DELETE CASCADE; index `ix_business_merge_new_id` (re-pointing on a later merge) |
| `merged_at` | timestamptz | no | |

### 2.3 `website`

One row per registrable domain.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | uuid | no | `gen_random_uuid()` | PK, `WebsiteId` |
| `domain` | text | no | | UNIQUE `uq_website_domain`. CHECK lower, CHECK `domain NOT LIKE 'www.%'` |
| `start_url` | text | no | | |
| `final_url` | text | yes | | |
| `fetch_status` | text | no | | `FetchStatus` of the **latest attempt** |
| `enrich_mode` | text | no | | `EnrichMode` of the latest attempt (never `off`) |
| `error` | text | yes | | Of the latest attempt |
| `mismatch` | boolean | no | `false` | Of the latest attempt |
| `crawled_at` | timestamptz | no | | Time of the latest attempt, any outcome |
| `last_success_at` | timestamptz | yes | | Time of the latest replacing crawl (section 5.1) |
| `consecutive_failures` | integer | no | `0` | Reset by a replacing crawl |
| `pages_crawled` | integer | no | `0` | Of the stored snapshot. CHECK `>= 0` |
| `title`, `description` | text | yes | | Snapshot |
| `cms` | text | yes | | `Cms`; snapshot |
| `pixels` | text[] | yes | | `Pixel` values. **`NULL` means `tech is None`**; `'{}'` means detected, none found |
| `mobile_friendly`, `https` | boolean | yes | | Snapshot |
| `email_host` | text | yes | | `EmailHost` |
| `email_count`, `verified_email_count`, `phone_count`, `social_count` | integer | no | `0` | Counters over current contacts, maintained in the same transaction as every contact write |
| `created_at`, `updated_at` | timestamptz | no | | |

Indexes: `uq_website_domain` (join from `business`, `get_fresh`); `ix_website_has_email` `(domain) WHERE email_count > 0` (lets `has_email = true` drive from `website`); `ix_website_pixels` GIN `(pixels)` (`pixels` filter).

### 2.4 `contact`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | uuid | no | `gen_random_uuid()` | PK, `ContactId` |
| `website_id` | uuid | no | | FK `website.id` ON DELETE CASCADE |
| `kind` | text | no | | `ContactKind` |
| `value` | text | no | | Email lower case, phone E.164, social canonical URL. CHECK `kind <> 'email' OR value = lower(value)` |
| `platform` | text | yes | | `SocialPlatform`. CHECK `(kind = 'social') = (platform IS NOT NULL)` |
| `mail_domain` | text | yes | generated | `GENERATED ALWAYS AS (CASE WHEN kind = 'email' THEN split_part(value, '@', 2) END) STORED` |
| `sources` | text[] | no | `'{}'` | Page URLs, CHECK `cardinality(sources) <= 10` |
| `confidence` | double precision | no | | CHECK 0..1 |
| `is_official` | boolean | no | `false` | |
| `flags` | text[] | no | `'{}'` | `ContactFlag` values, sorted |
| `first_seen_at`, `last_seen_at` | timestamptz | no | | |
| `retired_at` | timestamptz | yes | | Set when a replacing crawl no longer sees it (section 5.1). `NULL` = current |

Uniqueness key: `uq_contact_website_kind_value` UNIQUE `(website_id, kind, value)`. It is also the batch-load index (`website_id = ANY(...)`). `ix_contact_mail_domain` `(mail_domain) WHERE kind = 'email'` serves erasure by address and per-domain reads. In v1 a contact always belongs to a website; the listing phone lives on `business`.

### 2.5 `job`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | uuid | no | `gen_random_uuid()` | PK, `JobId` |
| `name` | text | no | | Copy of `spec.name` |
| `status` | text | no | `'pending'` | `JobStatus` |
| `stage` | text | no | `'queued'` | Copy of `progress.stage` |
| `stop_reason` | text | yes | | CHECK `(stop_reason IS NOT NULL) = (status IN ('partial','cancelled'))` |
| `error` | text | yes | | CHECK `(error IS NOT NULL) = (status = 'failed')` |
| `cancel_requested` | boolean | no | `false` | |
| `spec` | jsonb | no | | `JobSpec.model_dump(mode="json")` |
| `spec_version` | smallint | no | `1` | Lets the mapper upgrade old specs when `JobSpec` changes |
| `progress` | jsonb | no | | `Progress.model_dump(mode="json")` |
| `progress_updated_at` | timestamptz | no | | Copy of `progress.updated_at`, used as a monotonic guard |
| `area` | jsonb | yes | | `GeoArea` stored by `set_area`; reused on resume |
| `next_ordinal` | integer | no | `0` | Allocator for `job_cell.ordinal` |
| `created_by` | uuid | yes | | FK `app_user.id` ON DELETE SET NULL |
| `created_at` | timestamptz | no | | |
| `started_at`, `finished_at` | timestamptz | yes | | CHECK `(finished_at IS NOT NULL) = (status IN ('completed','partial','failed','cancelled'))` |

Indexes: `ix_job_created` `(created_at, id)` (job list, keyset); `ix_job_unfinished` `(created_at) WHERE status IN ('pending','running')` (`list_unfinished`).

### 2.6 `job_cell`

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | uuid | no | `gen_random_uuid()` | PK |
| `job_id` | uuid | no | | FK `job.id` ON DELETE CASCADE |
| `keyword` | text | no | | |
| `cell_id` | text | no | | `Cell.id` |
| `parent_cell_id` | text | yes | | |
| `depth`, `zoom` | integer | no | | CHECK `depth >= 0`, `zoom BETWEEN 1 AND 21` |
| `min_lat`, `min_lng`, `max_lat`, `max_lng`, `center_lat`, `center_lng` | double precision | no | | The cell geometry, so `Cell` is rebuilt without the planner |
| `ordinal` | integer | no | | Planner order within the job (section 6.2) |
| `status` | text | no | `'pending'` | `CellStatus` |
| `attempts` | integer | no | `0` | Incremented on every claim |
| `found`, `new_count` | integer | no | `0` | From the latest `finish_cell` |
| `truncated_reason` | text | yes | | `TruncationReason`; saturated cell that could not split |
| `created_at` | timestamptz | no | | |
| `claimed_at`, `finished_at` | timestamptz | yes | | |

Indexes: `uq_job_cell_job_keyword_cell` UNIQUE `(job_id, keyword, cell_id)` (idempotent `add_cells`, `finish_cell`); `ix_job_cell_claim` `(job_id, depth, ordinal) WHERE status = 'pending'` (`claim_next_cell`); `ix_job_cell_job_status` `(job_id, status)` (counts, `reset_running_cells`).

### 2.7 `job_result`

| Column | Type | Null | Notes |
|---|---|---|---|
| `job_id` | uuid | no | FK `job.id` ON DELETE CASCADE |
| `business_id` | uuid | no | FK `business.id` ON DELETE CASCADE |
| `distance_m` | double precision | yes | CHECK `>= 0` |
| `in_area` | boolean | no | |
| `linked_at` | timestamptz | no | |

PK `(job_id, business_id)` (membership, job-scoped lead queries). `ix_job_result_distance` `(job_id, distance_m, business_id)` (nearest-first). `ix_job_result_business` `(business_id)` (purge, row merge, "is this business in another job").

### 2.8 `lead_score`

| Column | Type | Null | Notes |
|---|---|---|---|
| `business_id` | uuid | no | FK `business.id` ON DELETE CASCADE |
| `profile` | text | no | |
| `total` | smallint | no | CHECK 0..100 |
| `parts` | jsonb | no | `[{"name","points","reason"}, …]` |
| `scored_at` | timestamptz | no | |

PK `(business_id, profile)`. `ix_lead_score_profile_total` `(profile, total, business_id)` (sort and `min_score`). A score is global per business and profile; the latest computation wins. A scorer that used job-relative values would make the last job win; 03 must keep scores job-independent.

### 2.9 Caches and reliability state

Semantics are owned by 03 (geocode), 04 (MX) and 06 (breaker, rate, canary, drift). Storage owns the columns and atomicity.

**`geocode_cache`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `key` | text | no | PK. Normalised query built by 03, e.g. `city|dhaka|BD` |
| `name`, `source` | text | no | |
| `center_lat`, `center_lng`, `min_lat`, `min_lng`, `max_lat`, `max_lng` | double precision | no | |
| `country_code` | text | yes | |
| `fetched_at` | timestamptz | no | |

**`mx_cache`** — not created in v1: the MX cache stays in memory (04 §9; `MxCacheRepo` rejected). Kept here for a later revision.

| Column | Type | Null | Notes |
|---|---|---|---|
| `domain` | text | no | PK, lower case |
| `succeeded` | boolean | no | |
| `valid`, `mail_exists` | boolean | yes | `CheckOutcome.valid` / `.exists`. CHECK `succeeded OR (valid IS NULL AND mail_exists IS NULL)` |
| `reason`, `email_host` | text | yes | |
| `checked_at` | timestamptz | no | |

**`breaker_state`** — columns follow the domain model `BreakerRecord` (01 §3.8, 06 B3.1; `multiplier`, `open_until`, `trials_started`, `trials_succeeded`, `last_trial_at` replace `reopen_count`, `half_open_trials_left`, `cooldown_s` below).

| Column | Type | Null | Notes |
|---|---|---|---|
| `target` | text | no | PK, e.g. `google.search`, `site:example.com` |
| `state` | text | no | `BreakerState` |
| `consecutive_failures`, `reopen_count`, `half_open_trials_left` | integer | no | Default 0 |
| `last_cause` | text | yes | `FailureCause` |
| `opened_at` | timestamptz | yes | |
| `cooldown_s` | double precision | yes | |
| `updated_at` | timestamptz | no | Index `ix_breaker_state_updated` for the stale sweep |

**`rate_state`** — not created in v1: the rate limiter is process-local (06 D5; `RateStore` rejected).

| Column | Type | Null | Notes |
|---|---|---|---|
| `target` | text | no | PK. Only `google.search`, `google.detail`, `nominatim` |
| `next_allowed_at` | timestamptz | no | |

**`canary_run`** — columns follow the domain model `CanaryRun` (06 B5.4), which replaces the draft below.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `started_at` | timestamptz | no | Index `ix_canary_run_started` (latest run for `/health/canary`) |
| `finished_at` | timestamptz | yes | |
| `query`, `mode` | text | no | Keyword plus location text; `CollectMode` |
| `ok` | boolean | no | |
| `places_found` | integer | no | |
| `field_coverage` | jsonb | no | `{field: fraction}` |
| `missing_fields` | text[] | no | |
| `block_kind`, `error` | text | yes | |

**`parser_drift`** — columns follow the domain model `DriftSample` (06 B5.4), one row per sample, which replaces the daily aggregate below.

| Column | Type | Null | Notes |
|---|---|---|---|
| `day` | date | no | UTC day |
| `source` | text | no | `PlaceSource` |
| `field` | text | no | PK is `(day, source, field)` |
| `fallback_hits`, `records` | bigint | no | Incremented atomically: `ON CONFLICT … DO UPDATE SET fallback_hits = parser_drift.fallback_hits + EXCLUDED.fallback_hits` |

### 2.10 Users, sessions, audit, exports, settings

Semantics are owned by 08 (auth), 07 (exports) and 06 (proxies).

**`app_user`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK, `UserId` |
| `email` | text | no | UNIQUE `uq_app_user_email`, CHECK lower |
| `display_name` | text | yes | |
| `password_hash` | text | no | Argon2id PHC string (section 9) |
| `role` | text | no | `UserRole` |
| `is_active` | boolean | no | Default `true` |
| `failed_logins` | integer | no | Default 0 |
| `locked_until`, `last_login_at` | timestamptz | yes | |
| `created_at`, `updated_at` | timestamptz | no | |

**`session`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `user_id` | uuid | no | FK `app_user.id` ON DELETE CASCADE; index `ix_session_user` |
| `token_hash` | text | no | UNIQUE. Hex SHA-256 of the random token; the token itself is never stored |
| `created_at`, `expires_at`, `last_seen_at` | timestamptz | no | Index `ix_session_expires` (sweep) |
| `revoked_at` | timestamptz | yes | |
| `user_agent` | text | yes | Truncated to 200 |
| `ip` | inet | yes | |

**`audit_log`** (append-only; content rules in section 12)

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `at` | timestamptz | no | Index `ix_audit_log_at` `(at, id)` |
| `actor_user_id` | uuid | yes | FK `app_user.id` ON DELETE SET NULL |
| `actor_label` | text | no | `system`, `cli`, or the user id as text |
| `action` | text | no | Dotted verb, e.g. `job.create`, `business.purge` |
| `target_type`, `target_id` | text | yes | Index `ix_audit_log_target` `(target_type, target_id)` |
| `details` | jsonb | no | Default `'{}'` |
| `ip` | inet | yes | |

**`export_file`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `created_by` | uuid | yes | FK `app_user.id` ON DELETE SET NULL |
| `format`, `profile` | text | no | `ExportFormat`, `ExportProfile` |
| `filter` | jsonb | no | The `LeadFilter` used |
| `status` | text | no | `ExportStatus` |
| `sha256` | text | yes | Hex digest of the finished file (07-CR1) |
| `row_count`, `size_bytes` | bigint | yes | |
| `path` | text | yes | Relative to the export directory; never an absolute path |
| `error` | text | yes | |
| `created_at` | timestamptz | no | Index `ix_export_file_created` |
| `finished_at`, `expires_at` | timestamptz | yes | |

**`app_setting`**: `key` text PK; `value` jsonb NOT NULL; `updated_at` timestamptz NOT NULL; `updated_by` uuid NULL (FK SET NULL). Holds non-secret settings edited in the UI (scoring profiles).

**`proxy`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `label` | text | no | UNIQUE. Never contains credentials |
| `scheme` | text | no | `http`, `https`, `socks5` |
| `url_enc` | text | no | Encrypted full URL (section 9) |
| `enabled` | boolean | no | Default `true` |
| `created_at`, `updated_at` | timestamptz | no | |

### 2.11 Outreach tables

Columns only. **[10-outreach.md](10-outreach.md) owns statuses, transitions and send rules.** Storage guarantees the constraints listed here.

**`smtp_account`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `label`, `host`, `from_email` | text | no | `from_email` CHECK lower |
| `port` | integer | no | CHECK 1..65535 |
| `encryption` | text | no | `none`, `starttls`, `ssl` |
| `username`, `from_name`, `reply_to`, `postal_address`, `test_recipient` | text | yes | |
| `password_enc` | text | yes | Encrypted (section 9) |
| `daily_cap`, `hourly_cap` | integer | no | CHECK `> 0` |
| `enabled` | boolean | no | Default `false` |
| `created_at`, `updated_at` | timestamptz | no | |

**`template`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `name` | text | no | UNIQUE |
| `subject`, `body_html`, `body_text` | text | no | |
| `created_by` | uuid | yes | FK SET NULL |
| `created_at`, `updated_at` | timestamptz | no | |
| `archived_at` | timestamptz | yes | |

**`campaign`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK, `CampaignId` |
| `name`, `status` | text | no | Status values are defined by 10 |
| `template_id`, `smtp_account_id` | uuid | no | FK ON DELETE RESTRICT |
| `filter` | jsonb | no | `LeadFilter` that selected recipients |
| `test_mode` | boolean | no | Default `false` |
| `subject_snapshot`, `body_html_snapshot`, `body_text_snapshot` | text | yes | Frozen at start |
| `total`, `sent`, `failed`, `skipped` | integer | no | Default 0; updated with `col = col + 1` only |
| `created_by` | uuid | yes | FK SET NULL |
| `created_at` | timestamptz | no | |
| `started_at`, `finished_at` | timestamptz | yes | |

**`campaign_recipient`** (the send log)

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `campaign_id` | uuid | no | FK ON DELETE CASCADE |
| `business_id`, `contact_id` | uuid | yes | FK ON DELETE SET NULL (the log outlives a purge) |
| `email` | text | no | CHECK lower. UNIQUE `(campaign_id, email)` |
| `status` | text | no | Defined by 10 |
| `attempts` | integer | no | Default 0 |
| `smtp_message_id`, `error` | text | yes | |
| `unsubscribe_token_hash` | text | yes | UNIQUE; hex SHA-256 |
| `queued_at` | timestamptz | no | |
| `sent_at` | timestamptz | yes | |

Indexes: `ix_campaign_recipient_claim` `(campaign_id, status)` (next recipient, `FOR UPDATE SKIP LOCKED`); `ix_campaign_recipient_email_sent` `(email, sent_at)` ("already contacted" guard).

**`suppression`**

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK |
| `kind` | text | no | `email` or `domain` |
| `value` | text | no | CHECK lower. UNIQUE `uq_suppression_kind_value (kind, value)` (send-time check) |
| `reason` | text | no | `unsubscribe`, `bounce`, `complaint`, `manual`, `import` |
| `campaign_id` | uuid | yes | FK SET NULL |
| `created_by` | uuid | yes | FK SET NULL |
| `created_at` | timestamptz | no | |

Suppression rows are never removed by any purge in section 12.

### 2.12 Jobs and reliability tables (06 C1)

`task_queue`, `block_event` and `worker_heartbeat` exactly as listed in 06 C1; `block_event` columns follow `BlockEvent` (01 §3.8).

### 2.13 `open_place` (migrations 0002, 0003)

Places from open datasets, apart from `business`; an area is replaced in one transaction or not at
all (an empty or mostly unusable input keeps the old rows).

| Column | Type | Null | Notes |
|---|---|---|---|
| `source_id` | text | no | PK |
| `area` | text | no | import label |
| `name` | text | no | CHECK not empty |
| `category`, `category_path`, `address` | text | yes | |
| `lat`, `lng` | double precision | no | |
| `phone_e164`, `phone_line_type`, `email`, `website_url`, `social_url` | text | yes | |
| `confidence` | double precision | yes | 0..1; null when not stated |
| `imported_at` | timestamptz | no | |
| `name_key` | text | no | generated: lower-case name without spaces and listed punctuation; keeps `+`, `#` and combining marks |

Indexes on `area`, `phone_e164`, `name_key`.

Lead board merge (`lead_board_sql.py`), "never lose a business or a contact": same non-empty
`name_key` within about 150 m, or within about 1 km with the same phone as well. A similar name is
not a match. A place that matches more than one Google lead is ambiguous: it fills none and stays
listed. The Google row fills gaps from all matches that pass `min_confidence` (unknown passes). A
matched place is hidden only when each of its contacts is shown on that row; text search still
finds the row by that place's name and address. Emails flagged `mx_fail` or `disposable` are not chosen.

Lead board search: the typed kind of business is read by `domain.understand_category` (synonyms,
plurals, a few typos, Bangla) and matched on the category text with PostgreSQL regular
expressions; every word of the name/area search must appear. `only` narrows to one exact
category, and the page reports the most common categories of the match.

## 3. Dedup identity for `business`

One real-world business is one row across all jobs. Precedence: `place_id`, then `cid`, then `data_id`, then the fallback fingerprint.

### 3.1 Identity keys

- Id keys of an incoming `Place`: `pid:<place_id>`, `cid:<cid>`, `did:<data_id>` for each non-null id (same strings as `PlaceIds.dedup_key()`).
- Fingerprint key: `fp:<fingerprint>` when a fingerprint can be computed (3.2).
- A place with no id key and no fingerprint raises `InvalidInput`. The parser already discards such records; the repository does not rely on that.
- Null ids: the three partial unique indexes ignore nulls, so any number of rows may lack a given id while a present id is unique. A row with no Google id at all is kept unique by `uq_business_fingerprint_idless`.

### 3.2 Fingerprint (pure, `identity.py`)

`norm_text(s)`: (1) Unicode NFKC; (2) `str.casefold()`; (3) replace every character whose Unicode general category does not start with `L`, `M` or `N` with one space; (4) collapse runs of whitespace and strip. Combining marks are kept on purpose: removing them corrupts Bangla and other Indic text.

1. `n = norm_text(place.name)`.
2. `a = norm_text(address.full)`; if `address.full` is `None`, use the non-null values of `street, city, postal_code, region, country_code` joined by a space; if all are `None`, `a = ""`.
3. `c = f"{floor(lat*10000 + 0.5)},{floor(lng*10000 + 0.5)}"` (integers, about 11 m buckets), or `""` when `location` is `None`.
4. If `a == ""` and `c == ""` the fingerprint is `None` (a name alone is not an identity).
5. `fingerprint = "1:" + sha256(f"{n}|{a}|{c}".encode("utf-8")).hexdigest()`. The leading `1` is the algorithm version.

The stored fingerprint is recomputed from the merged row on every upsert while the row has at least one Google id. For a row with no Google id it is the identity and stays fixed. Known limits, accepted: names differ by search language, and a coordinate on a bucket edge can round either way; both only weaken the fallback, never the id match.

### 3.3 Resolution (inside the upsert transaction, `READ COMMITTED`)

1. Build the keys. For each key, in ascending order of `k = int.from_bytes(sha256(key).digest()[:8], "big", signed=True)`, run `SELECT pg_advisory_xact_lock(:k)` (at most four statements).
2. Lock the candidates:
   ```sql
   SELECT * FROM business
   WHERE place_id = :pid OR cid = :cid OR data_id = :did
      OR fingerprint = :fp OR prior_ids && :id_keys
   ORDER BY first_seen_at, id
   FOR UPDATE;
   ```
3. Classify each candidate. **Id match**: it shares a current id with the place, or one of the place's id keys is in its `prior_ids`. **Fingerprint match**: equal fingerprint, not an id match, and *compatible*, meaning that for each of the three id kinds at most one side has a value. Other candidates are ignored.
4. Choose the target:
   - one or more id matches: the target is the id match with the earliest `(first_seen_at, id)`; if there are several, merge the others into it (3.4). Fingerprint matches are ignored.
   - no id match, one or more fingerprint matches: the earliest one. The others are left alone.
   - nothing: `INSERT` a new row (`created = True`).
5. Apply the merge policy (section 4) to the target with one `UPDATE`.

Id columns on update: an incoming non-null id that differs from the stored one replaces it, and the old value's key is appended to `prior_ids` (distinct, last 20). An incoming null keeps the stored id. An incoming id that is already in the row's `prior_ids` is ignored. So a record that first arrived with only a `cid` and later arrives with `place_id` and the same `cid` matches by `cid` and the row gains the `place_id`; a later record carrying only that `place_id` matches the same row.

### 3.4 Row merge (several id matches)

It happens when two rows were created from records that shared no key, and a later record links them (for example row A has only a `cid`, row B only a `place_id`, and the new record has both).

1. Survivor = earliest `(first_seen_at, id)`. `first_seen_at` of the survivor becomes the minimum over all merged rows and `place.fetched_at`; `seen_count` is the sum.
2. Fold each other row into the survivor: content fields fill nulls only, union fields are united, null ids are filled, conflicting ids go to `prior_ids`, `prior_ids` are united.
3. Re-point dependents: copy `job_result` rows to the survivor with `ON CONFLICT DO NOTHING`; update `campaign_recipient.business_id`; update `business_merge.new_id` rows that pointed at a merged row; insert `business_merge(old_id, new_id, merged_at)`.
4. `DELETE` the other rows (cascade removes their `job_result` and `lead_score`). Do this **before** the survivor `UPDATE`, because the unique indexes are not deferrable.
5. Continue with step 5 of 3.3. `changed_fields` contains `ids`.

`BusinessRepo.get(old_id)` follows `business_merge` once. Chains never form because step 3 re-points older entries.

### 3.5 Why this approach, and why it is race-free

A single `INSERT … ON CONFLICT … DO UPDATE` cannot do this job: it arbitrates on one unique index while a place has up to four keys, it cannot unite two existing rows, and the merge policy needs the old values to report `changed_fields`. So the upsert is one short transaction: advisory locks, `SELECT … FOR UPDATE`, then `INSERT` or `UPDATE`.

- Two transactions for records that share a key are serialised by the advisory lock on that key. Under `READ COMMITTED` the statement after the lock takes a new snapshot, so the second transaction sees the first one's committed row. This is why the transaction must not run at `REPEATABLE READ`.
- Two transactions that share no key but resolve to the same existing row are serialised by the row lock.
- Advisory locks are taken in one global order and rows are locked in `(first_seen_at, id)` order, which removes the common deadlocks. A remaining deadlock (`40P01`) is retried (section 10).
- The partial unique indexes stay as the last line of defence. A unique violation (`23505`) aborts and retries the whole transaction, which then finds the row.
- `first_seen_at` is only ever written as `LEAST(first_seen_at, :fetched_at)`, and a row is inserted only when no candidate exists under the locks, so it cannot be lost or reset.

## 4. Merge policy

Implemented as a pure function `merge.merge_business(existing, incoming) -> (new_values, changed_fields)` driven by the table below, then written with one `UPDATE … WHERE id = :id` on the locked row. No field has ad-hoc logic outside this table.

Rules:

- **LATEST**: latest non-null wins. `new if new is not None else old`.
- **LATEST-EQ**: keep the existing value unless the new one is non-null **and different under the field's equivalence test**. An equivalent value leaves the stored value untouched and is not a change.
- **FILL**: first non-null wins. Only a null is filled.
- **UNION**: set union; nothing is ever removed.
- **Stale observation**: if `place.fetched_at < existing.last_seen_at`, every LATEST and LATEST-EQ field behaves as FILL, and `last_source` is not changed. Old data never displaces newer data.

| Field(s) | Rule | Detail | `changed_fields` name |
|---|---|---|---|
| `place_id`, `cid`, `data_id` | section 3.3 | | `ids` |
| `name` | LATEST | Exact string comparison | `name` |
| `primary_category` | LATEST | | `primary_category` |
| `categories` | UNION | Existing order kept, unseen values appended; `categories_lc` rebuilt | `categories` |
| `address_full`, `street`, `city`, `postal_code`, `region`, `country_code` | LATEST per part | A new record with only `full` keeps the stored parts | `address` |
| `lat`, `lng` | LATEST-EQ, as a pair | Equivalent when both differ by less than `1e-6` | `location` |
| `phone_raw` and the `phone_*` group | Group | New `phone` not null: replace `phone_raw` and the whole group, unless `phone.e164` equals the stored one (then nothing changes). New `phone` null and `phone_raw` not null: replace `phone_raw` only if the stored `phone_e164` is null. `phone_raw` null: keep everything | `phone_raw`, `phone` |
| `website_url`, `website_kind`, `website_domain` | Group, LATEST-EQ | New URL null: keep all three (kind `none` never erases a known site). New URL not null: equivalent when kind and `website_domain` are equal and the domain is not null (keep the stored URL); otherwise replace all three. Kind `invalid` never replaces another kind | `website_url`, `website_kind` |
| `rating`, `review_count` | LATEST, independent | `0` and `0.0` are values. A null count never erases a stored count. Decreases are accepted | `rating`, `review_count` |
| `price_level`, `status_text`, `description`, `reservation_url`, `order_url`, `menu_url` | LATEST | | same as the `Place` field |
| `hours` | LATEST | Whole object replaced; days are never mixed | `hours` |
| `plus_code`, `timezone`, `maps_url`, `thumbnail_url` | FILL | Stable facts, or URLs that vary per request and would only create noise | same as the `Place` field |
| `attributes` | UNION | Union of groups, and of options inside each group | `attributes` |
| `last_source` | Set to `place.source` | Unless stale | not reported |
| `first_seen_at` | `LEAST(old, place.fetched_at)` | | not reported |
| `last_seen_at` | `GREATEST(old, place.fetched_at)` | | not reported |
| `seen_count` | `+ 1` | | not reported |
| `updated_at` | `clock.now()` when `changed_fields` is not empty | | not reported |
| `fingerprint` | Recomputed (3.2) | | not reported |

`UpsertResult.changed_fields`: the names in the last column whose stored value differs after the upsert. On `created = True` it is the name of every field stored non-null and non-empty. Bookkeeping fields are never listed. An upsert that changes nothing returns an empty set and still advances `last_seen_at` and `seen_count`.

## 5. Website and contacts

### 5.1 `WebsiteRepo.save(profile)`

A crawl is **replacing** when `fetch_status in {HTTP, RENDERED}` and `mismatch` is false. Anything else (blocked, timeout, DNS error, mismatch, …) is **status-only**.

One transaction:

1. `INSERT INTO website (…) VALUES (…) ON CONFLICT (domain) DO UPDATE SET updated_at = EXCLUDED.updated_at RETURNING *, (xmax = 0) AS inserted`. This creates or row-locks the domain, so two saves of one domain are serialised.
2. If the row existed and `profile.crawled_at < row.crawled_at`, return the id and change nothing (an older result arrived late).
3. Always write the status fields: `fetch_status`, `enrich_mode`, `error`, `mismatch`, `crawled_at`, `start_url`, `final_url = COALESCE(new, old)`, and `consecutive_failures` (`0` when replacing, else `+ 1`).
4. Status-only crawl: stop here. Snapshot columns and contacts are untouched.
5. Replacing crawl:
   1. Snapshot columns: `pages_crawled`, `last_success_at = crawled_at`, `title`, `description`, `email_host` with `COALESCE(new, old)`. If `profile.tech` is not `None`, replace `cms`, `pixels`, `mobile_friendly`, `https` together; if it is `None`, keep them.
   2. Upsert every contact on `(website_id, kind, value)`: set `platform`, `sources`, `confidence`, `is_official`, `last_seen_at`, `retired_at = NULL`; `flags` = new flags, plus the stored `mx_ok` / `mx_fail` when the new set has neither (verification survives a re-crawl).
   3. Retire contacts the crawl did not see: `retired_at = crawled_at`, `is_official = false`. **Only when `profile.pages_crawled >=` the previous snapshot's `pages_crawled`**; a shallower crawl cannot retire what a deeper one found.
   4. Recompute the four counters from current (`retired_at IS NULL`) contacts.

`save` never deletes a contact row. Retired contacts are excluded from every read and removed by the sweep (section 12). A retired contact that is seen again becomes current and keeps its `first_seen_at`.

### 5.2 Reading

- `get_fresh(domain, max_age_s)` returns the profile when `crawled_at >= clock.now() - ttl`, else `None`. `ttl = max_age_s` when the latest attempt is conclusive (`HTTP`, `RENDERED`, `NON_HTML`, `UNSAFE_TARGET`, `TOO_LARGE`), else `min(max_age_s, website_failure_ttl_s)`. `max_age_s <= 0` always returns `None`. The domain is lower-cased; no other normalisation.
- The returned `WebsiteProfile` carries the status fields of the latest attempt and the snapshot fields and current contacts of the last replacing crawl. So a blocked re-crawl yields `fetch_status = BLOCKED` with the earlier contacts.
- While `mismatch` is true the mapper returns `contacts = ()` (contract invariant). The rows are kept and reappear when a later crawl clears the flag.
- Contact order in a profile: `kind`, then `is_official DESC`, `confidence DESC`, `value`.

### 5.3 Mail checks (CR-4 rejected)

There is no storage-side `apply_mail_check`. The orchestrator folds checks into the profile with `MailCheckApplier` (04 §11.3) and calls `save` once; section 5.1 step 5.2 keeps stored `mx_ok` / `mx_fail` flags when a re-crawl brings neither.

## 6. Jobs and cells

### 6.1 Job row

- `create` inserts status `PENDING`, `Progress(stage=QUEUED, all counters 0, updated_at=now)`.
- `transition(job_id, *, expected, to, stop_reason, error)` (replaces `set_status`, 06 CR-1) is one compare-and-set `UPDATE … WHERE id = :id AND status = ANY(:expected)`. Zero rows returns `False` (another actor won) or raises `NotFound` (no such job). A `to` that is not reachable from every status in `expected` per this table raises `InvalidInput`. When a transition is taken is decided in 06:

| From | To |
|---|---|
| `pending` | `running`, `cancelled`, `failed` |
| `running` | `completed`, `partial`, `failed`, `cancelled` |
| `partial`, `failed`, `cancelled` | `pending`, only through `prepare_resume` (one transaction: clears `stop_reason`, `error`, `finished_at`, the cancel flag; `blocked`/`failed`/`running` cells to `pending`; stage `queued`; returns `False` when the guard fails) |
| `completed` | none |

- Entering `running`: `started_at = COALESCE(started_at, now)`. Entering a final status: `finished_at = now`. `set_area` writes `job.area` once per job (a second call with a different area raises `Conflict`).
- Arguments: `PARTIAL` without `stop_reason`, or `FAILED` without `error`, raises `InvalidInput`. `CANCELLED` without `stop_reason` stores `StopReason.CANCELLED`. Other statuses ignore both arguments.
- `update_progress`: `UPDATE job SET progress = :p, stage = :stage, progress_updated_at = :t WHERE id = :id AND progress_updated_at <= :t`. A late, older progress write is dropped. It never touches `status` or `cancel_requested`.
- `request_cancel`: `UPDATE job SET cancel_requested = true WHERE id = :id AND status IN ('pending','running')`. Zero rows: `NotFound` or `Conflict` (already finished). `is_cancel_requested` reads the one column.
- `list_unfinished`: `status IN ('pending','running')` ordered by `created_at`. `list(page)`: `created_at DESC, id DESC` with the cursor of section 8.4.

### 6.2 Cells

- `add_cells` is idempotent and allocates ordinals atomically:
  ```sql
  WITH alloc AS (UPDATE job SET next_ordinal = next_ordinal + :n WHERE id = :job
                 RETURNING next_ordinal - :n AS base)
  INSERT INTO job_cell (job_id, keyword, cell_id, …, ordinal, status, created_at)
  SELECT :job, :keyword, v.cell_id, …, alloc.base + v.idx, 'pending', :now
  FROM alloc, unnest(…) WITH ORDINALITY AS v(…, idx)
  ON CONFLICT (job_id, keyword, cell_id) DO NOTHING;
  ```
  The `job` row lock serialises concurrent calls. An unknown job gives an empty `alloc`; the repository then raises `NotFound`. Gaps in ordinals are fine. Re-adding an existing cell never resets its status.
- `claim_next_cell`:
  ```sql
  UPDATE job_cell SET status = 'running', claimed_at = :now, attempts = attempts + 1
  WHERE id = (SELECT id FROM job_cell
              WHERE job_id = :job AND status = 'pending'
              ORDER BY depth, ordinal LIMIT 1
              FOR UPDATE SKIP LOCKED)
  RETURNING *;
  ```
  Order is depth first (the initial grid before any child), then planner order. Two workers never get the same cell and never wait for each other.
- `finish_cell`: `UPDATE … SET status, found, new_count, truncated_reason, finished_at WHERE job_id AND keyword AND cell_id AND status = 'running'`. `truncated_reason` is only allowed with `DONE`. Zero rows: if the cell already has the requested status it is a no-op, otherwise `Conflict`. Status `RUNNING` is rejected with `InvalidInput`. Status `PENDING` is allowed and means "release for retry" (used by the block retry policy).
- `reset_running_cells`: `running` to `pending`, `claimed_at = NULL`, returns the count.
- `link_result`: `INSERT … ON CONFLICT (job_id, business_id) DO UPDATE SET distance_m = COALESCE(EXCLUDED.distance_m, job_result.distance_m), in_area = EXCLUDED.in_area RETURNING (xmax = 0)`. The returned boolean is the result. An unknown job or business raises `NotFound`.

- `get_counts` returns `JobCounts` (06 CR-4) in one statement per table: cells grouped by status and by keyword (rows ever created, including `split` parents), truncated cells, and `job_result` totals (`results_new` = linked businesses whose `first_seen_at >= job.started_at`). `list_cells` returns `CellRecord` rows ordered by `(depth, ordinal)`.
- `list_detail_candidates` (06 CR-9): in-area results of the job with at least one of the `required` fields null and `detail_checked_at` null or older than `recheck_after_s`, ordered by `distance_m` (nulls last), then `business_id`. `BusinessRepo.mark_detail_checked` sets `detail_checked_at`.

Requirement on 06: when a cell is split, call `add_cells(children)` **before** `finish_cell(SPLIT)`. A crash between the two then leaves the parent `RUNNING`, it is reset on resume, and the idempotent `add_cells` repeats safely. The other order can lose coverage.

## 7. Other repositories

Final signatures are in 01 §4.6. Rows marked *deferred* or *rejected* are not part of the Phase 1 contract (D: 05-CR5).

| Port | Methods | Tables | Owner |
|---|---|---|---|
| `ScoreRepo` | `save_many(items: Sequence[tuple[BusinessId, LeadScore]])`: upsert on `(business_id, profile)` | `lead_score` | 03 |
| `ScoreProfileRepo` | `list`, `save`, `delete` of custom `ScoreProfile`s | `app_setting` (key `scoring.profiles`) | 03 |
| `GeocodeCache` | `get(key, max_age_s) -> GeoArea | None`, `put(key, area)` | `geocode_cache` | 03 |
| *rejected* `MxCacheRepo` | `get(domain, max_age_s) -> tuple[CheckOutcome, EmailHost | None] | None`, `put(domain, outcome, host)` | `mx_cache` | 04 |
| *replaced by `HealthRepo`* `BreakerStore` | `load_all()`, `mutate(target, fn)`: runs the pure `fn(old) -> new` under a row lock (`INSERT … ON CONFLICT DO NOTHING`, then `SELECT … FOR UPDATE`, then `UPDATE`), `purge_stale(before)` | `breaker_state` | 06 |
| *rejected* `RateStore` | `reserve(target, interval_s) -> datetime`: one statement, `INSERT … ON CONFLICT (target) DO UPDATE SET next_allowed_at = GREATEST(rate_state.next_allowed_at, :now) + :interval RETURNING next_allowed_at - :interval` | `rate_state` | 06 |
| `HealthRepo` | 01 §4.6 (06 CR-10): breakers, canary runs, drift samples, block events, worker heartbeat | `breaker_state`, `canary_run`, `parser_drift`, `block_event`, `worker_heartbeat` | 06 |
| *deferred (08)* `UserRepo` | `create`, `get`, `get_by_email`, `list`, `delete`, `set_password(user_id, SecretStr)`, `verify_password(email, SecretStr) -> User | None` | `app_user` | 08 |
| *deferred (08)* `SessionRepo` | `create(user_id, token_hash, expires_at, …)`, `get_valid(token_hash)`, `touch`, `revoke`, `revoke_all(user_id)` | `session` | 08 |
| *deferred (08)* `AuditRepo` | `add(entry)`, `list(page)`; no update, no delete | `audit_log` | 08 |
| `ExportRepo` | `create`, `get`, `set_running`, `set_ready(…, sha256, …)`, `set_failed`, `list(page)`, `count_active`, `list_stale_running` | `export_file` | 07 |
| *deferred (08)* `SettingsRepo`, `ProxyRepo` | `get(key)`, `put(key, value)`; proxy CRUD returning `SecretStr` URLs | `app_setting`, `proxy` | 08, 06 |
| *deferred (10)* Outreach repos | SMTP account, template, campaign, recipient, suppression | 2.11 | 10 |
| `MaintenanceRepo` | Section 12; `sweep` returns `SweepResult` | several | 05 |

## 8. Read model

### 8.1 Types (exported from `domain.models`; `LeadSort` from `domain.enums`; final in 01 §3.7)

```python
class LeadSort(StrEnum): SCORE, DISTANCE, RATING, REVIEW_COUNT, LAST_SEEN, NAME

class LeadFilter:                                   # every field optional; set fields are AND-ed
    job_id: JobId | None = None
    business_ids: frozenset[BusinessId] | None = None        # 1..1000
    q: str | None = None                                     # 2..100 chars after strip
    country: str | None = None                               # ISO alpha-2, upper case
    city: str | None = None
    category: str | None = None
    has_email: bool | None = None                            # None = do not filter
    has_verified_email: bool | None = None
    has_phone: bool | None = None
    phone_line_type: frozenset[PhoneLineType] | None = None  # any of; not empty
    has_website: bool | None = None
    website_kind: frozenset[WebsiteKind] | None = None       # any of; not empty
    has_social: bool | None = None
    min_rating: float | None = None                          # 0..5
    min_reviews: int | None = None                           # >= 0
    min_score: int | None = None                             # 0..100
    score_profile: str | None = None
    has_pixels: bool | None = None
    pixels: frozenset[Pixel] | None = None                   # any of; not empty
    cms: frozenset[Cms] | None = None                        # any of; not empty
    in_area: bool | None = None                              # needs no job_id: True = in area in at least one linked job, False = out of area in every linked job
    bbox: BBox | None = None
    seen_after: datetime | None = None
    sort: LeadSort = LeadSort.LAST_SEEN
    descending: bool | None = None                           # None = the sort's default direction

class PageRequest:
    limit: int = 50                                 # 1..200
    cursor: str | None = None
    with_total: bool = False                        # honoured only when cursor is None

class Page[T]:
    items: tuple[T, ...]
    next_cursor: str | None                         # None = last page
    total: int | None                               # None = not requested or not available
    total_is_lower_bound: bool = False
```

`sort` lives in `LeadFilter` because `stream(flt)` takes no page request and an export must be ordered too. Validators: `sort = DISTANCE` requires `job_id`, but `in_area` does not: without `job_id`, `in_area=True` selects leads that are in area for at least one job they are linked to (`EXISTS` over `job_result` for that business with that `in_area` value) and `in_area=False` selects leads that are out of area in every job they are linked to; with `job_id` the behaviour is unchanged, and violations raise a Pydantic validation error. The score profile used for `LeadView.score`, `min_score` and the score sort is `flt.score_profile`, else the job's `spec.score_profile` when `job_id` is set, else `"default"`.

### 8.2 Query shape (no N+1)

Exactly two queries per page, three with a total.

```sql
SELECT b.*, w.*, ls.total, ls.parts, jr.distance_m, jr.in_area        -- explicit column lists in code
FROM business b
[JOIN job_result jr ON jr.business_id = b.id AND jr.job_id = :job_id]  -- only when job_id is set
LEFT JOIN website w     ON w.domain = b.website_domain
LEFT JOIN lead_score ls ON ls.business_id = b.id AND ls.profile = :profile
WHERE <filters> AND <keyset predicate>
ORDER BY <sort expr> <dir>, b.id <dir>
LIMIT :limit + 1;
```

Every join is to at most one row, so the result has one row per business. The extra row tells whether a next page exists and is dropped. Then all contacts of the page come from one query:

```sql
SELECT * FROM contact
WHERE website_id = ANY(:website_ids) AND retired_at IS NULL
ORDER BY website_id, kind, is_official DESC, confidence DESC, value;
```

They are grouped by `website_id` in memory; businesses that share a domain share the group. Without `job_id`, `distance_m` and `in_area` are `None`. `get(business_id)` uses the same statements with `b.id = :id` and profile `"default"`.

`stream(flt)` runs the first statement, without keyset and limit, through a **server-side cursor** (`session.stream(stmt.execution_options(yield_per=N))`, `N = db_stream_chunk_rows`) in its own `REPEATABLE READ, READ ONLY` transaction, so an export is one consistent snapshot. For each chunk it runs the contact query on the same connection between fetches, then yields the leads. The generator closes the cursor and ends the transaction in `finally`, including when the consumer stops early. Memory use is bounded by one chunk.

### 8.3 Filters

| Filter | SQL | Supported by |
|---|---|---|
| `job_id` | Inner join `job_result` | PK `(job_id, business_id)` |
| `business_ids` | `b.id = ANY(:ids)` | PK |
| `q` | `b.search_text LIKE '%' || :q_escaped || '%'`; `q` is lower-cased and `\`, `%`, `_` are escaped | `ix_business_search_trgm` (3+ characters; 2 characters fall back to a scan) |
| `country`, `city` | `b.country_code = :c`; `lower(b.city) = lower(:city)` | `ix_business_country_city` |
| `category` | `b.categories_lc @> ARRAY[lower(:category)]` | `ix_business_categories_lc` |
| `has_email` | `COALESCE(w.email_count, 0) > 0` (or `= 0`) | `ix_website_has_email`, then `ix_business_website_domain` |
| `has_verified_email` | `COALESCE(w.verified_email_count, 0) > 0` (or `= 0`) | Same join |
| `has_phone` | `(b.phone_e164 IS NOT NULL OR COALESCE(w.phone_count, 0) > 0)`, negated for `false` | Residual |
| `phone_line_type` | `b.phone_line_type = ANY(:types)` (listing phone only) | Residual |
| `has_website` | `b.website_kind = 'site'` (or `<> 'site'`) | Residual |
| `website_kind` | `b.website_kind = ANY(:kinds)` | Residual |
| `has_social` | `(b.website_kind = 'social_only' OR COALESCE(w.social_count, 0) > 0)`, negated for `false` | Residual |
| `min_rating`, `min_reviews` | `b.rating >= :r`; `b.review_count >= :n` (unknown values do not match) | `ix_business_rating_sort`, `ix_business_reviews_sort` |
| `min_score` | `ls.total >= :s` | `ix_lead_score_profile_total` |
| `has_pixels`, `pixels` | `cardinality(w.pixels) > 0` (negated: `COALESCE(cardinality(w.pixels), 0) = 0`); `w.pixels && :pixels` | `ix_website_pixels` |
| `cms` | `w.cms = ANY(:cms)` | Residual |
| `in_area` | With `job_id`: `jr.in_area = :v`. Without `job_id`: `in_area=True` selects businesses that have a `job_result` link with `in_area = true`; `in_area=False` selects businesses that have at least one link and none with `in_area = true` | PK of `job_result`; without `job_id`, `ix_job_result_business` |
| `bbox` | `b.lat BETWEEN :min_lat AND :max_lat AND b.lng BETWEEN :min_lng AND :max_lng` | `ix_business_lat_lng` |
| `seen_after` | `b.last_seen_at >= :t` | `ix_business_last_seen` |

"Residual" filters are low-cardinality and are evaluated on rows found through another index. All values are bind parameters; the builder in `lead_query.py` never formats values into SQL. A box that crosses the antimeridian is two requests (the `BBox` model requires `min < max`).

### 8.4 Sorting, keyset cursor, totals

| `LeadSort` | Sort expression (never null) | Default direction | Index |
|---|---|---|---|
| `LAST_SEEN` | `b.last_seen_at` | descending | `ix_business_last_seen` |
| `SCORE` | `COALESCE(ls.total, -1)` | descending | `ix_lead_score_profile_total` |
| `DISTANCE` | `COALESCE(jr.distance_m, 'Infinity'::float8)` | ascending | `ix_job_result_distance` |
| `RATING` | `COALESCE(b.rating, -1)` | descending | `ix_business_rating_sort` |
| `REVIEW_COUNT` | `COALESCE(b.review_count, -1)` | descending | `ix_business_reviews_sort` |
| `NAME` | `lower(b.name COLLATE "C")` | ascending | `ix_business_name_sort` |

Unknown values sort as the lowest value, except distance, where unknown is the farthest. The tie-breaker is always `b.id` in the same direction. Keyset predicate: `(expr, b.id) < (:k, :id)` when descending, `>` when ascending (row comparison). Jobs are listed with expression `created_at`, descending.

Cursor encoding (`cursor.py`, pure):

1. Payload: compact JSON `{"v":1,"q":"lead"|"job","s":<sort value>,"d":"asc"|"desc","k":<key>,"i":<uuid>,"f":<filter hash>}`. `k` is an integer for score and review count, integer microseconds since the epoch for timestamps, a `repr` string for floats (`"inf"` allowed), a string for names.
2. `f` = first 16 hex characters of SHA-256 over the canonical JSON of the filter (`model_dump(mode="json")` without `sort` and `descending`, keys sorted, list values sorted). For jobs `f` is `""`.
3. Token = `b64url(payload) + "." + b64url(HMAC-SHA256(cursor_key, payload)[:16])`, no padding. `cursor_key` is derived in section 9.
4. Decoding rejects, with the same `InvalidInput("invalid cursor")`: a token longer than 1 024 characters, bad base64 or JSON, a MAC mismatch (constant-time compare), `v != 1`, and a `q`, `s`, `d` or `f` that does not match the current request.

Stability guarantee: rows whose sort key does not change between requests are returned exactly once across a full walk, whatever is inserted or deleted meanwhile. A row whose key changes during the walk may be seen twice or skipped (inherent to keyset paging on a mutable key).

Totals: computed only when `with_total` is true and `cursor` is `None`, as `SELECT count(*) FROM (SELECT 1 FROM … WHERE <filters> LIMIT :cap + 1) s` with `cap = lead_count_cap` and `SET LOCAL statement_timeout = '2s'`. A result above `cap` returns `total = cap, total_is_lower_bound = True`. A timeout returns `total = None`; the page itself still succeeds. Later pages never count.

The count runs in its own transaction, after the page query, so its timeout cannot abort the page.

## 9. Secrets at rest (`secrets.py`)

- Master secret: `LEADATLAS_SECRET_KEY`, at least 32 characters, else `ConfigError` at startup.
- Sub-keys by HKDF-SHA256 (`cryptography`), salt `b"leadatlas.v1"`: `info=b"storage.fernet.v1"` gives 32 bytes, url-safe base64 encoded, used as the Fernet key; `info=b"storage.cursor.v1"` gives the cursor HMAC key.
- `SecretBox.encrypt(str) -> str` and `SecretBox.decrypt(str) -> SecretStr` use Fernet (authenticated encryption). Encrypted columns: `smtp_account.password_enc`, `proxy.url_enc`. Repositories return `SecretStr`; plaintext never appears in logs, `repr`, audit details or error messages. A token that cannot be decrypted raises `StorageError("secret cannot be decrypted; check LEADATLAS_SECRET_KEY")`.
- Rotation: `LEADATLAS_SECRET_KEY_PREVIOUS` (optional, comma separated) builds a `MultiFernet([current, *previous])`: decrypt tries all, encrypt uses the current key. `MaintenanceRepo.reencrypt_secrets()` rewrites every `*_enc` column in one transaction (`MultiFernet.rotate`); after it the previous key can be removed. Cursors signed with an old key are rejected and the client restarts paging. Sessions are not affected.
- Tokens (session, unsubscribe): random 32 bytes generated by the caller; only the hex SHA-256 is stored.
- User passwords: Argon2id through `argon2-cffi` `PasswordHasher` with library defaults, stored as the PHC string. Hashing and verification run in `asyncio.to_thread`. `verify_password` verifies against a fixed dummy hash when the user does not exist (equal timing), and re-hashes when `check_needs_rehash` is true. Plaintext passwords enter storage only as `SecretStr` and are never stored or logged.

## 10. Sessions and transactions (`db.py`)

- One `AsyncEngine` per process: `pool_size = db_pool_size`, `max_overflow = db_max_overflow`, `pool_pre_ping = True`, `pool_recycle = 1800`. asyncpg `server_settings`: `application_name = leadatlas`, `timezone = UTC`, `statement_timeout = db_statement_timeout_ms`, `lock_timeout = db_lock_timeout_ms`, `idle_in_transaction_session_timeout = 60000`.
- `async_sessionmaker(expire_on_commit=False, autoflush=False)`.
- Unit of work: `Database.run(fn, *, isolation=None, read_only=False, idempotent=True)` opens a new `AsyncSession`, begins one transaction, calls `await fn(session)`, commits, and rolls back on any exception. **Every public repository method is exactly one `run` call**, so one method is one transaction. There is no ambient or cross-repository transaction in v1, and a session is never shared between asyncio tasks or stored on a repository. Calls that must be atomic together are one repository method (for example the whole upsert, the whole `save`, each purge).
- Isolation: `READ COMMITTED` everywhere (required by section 3.5), except `stream()` which uses `REPEATABLE READ, READ ONLY`.
- Retry, inside `run`, at most `db_retry_attempts` (3) retries after the first try, waiting 0.05 s, 0.2 s, 0.8 s, each multiplied by `rng.uniform(0.5, 1.5)`, through `clock.sleep`:

| SQLSTATE or error | Meaning | Retried |
|---|---|---|
| `40001` | Serialization failure | Always |
| `40P01` | Deadlock detected | Always |
| `55P03` | Lock not available (`lock_timeout`) | Always |
| `23505` | Unique violation | Only in `BusinessRepo.upsert`, `WebsiteRepo.save`, `link_result` (a concurrent insert won) |
| `08xxx`, `57P01`, driver connection errors | Connection lost | Only when `idempotent=True`. `claim_next_cell` is the one non-idempotent method; a lost claim leaves a `RUNNING` cell that resume resets |
| `57014` | Statement timeout | Never (except the count, which degrades to `total = None`) |

- Error translation: no `sqlalchemy` or `asyncpg` exception leaves the module. After retries are exhausted, or for any other database error, raise `StorageError` with the original as `__cause__`. A foreign-key violation (`23503`) on a caller-supplied id becomes `NotFound`. A check violation (`23514`) is a programmer error and becomes `StorageError`.
- Longer limits by `SET LOCAL statement_timeout`: purge and re-encrypt 120 s; `stream()` sets `idle_in_transaction_session_timeout = 0` (a slow export consumer must not be killed); each cursor fetch still obeys the normal statement timeout.

## 11. Migrations

- Layout: `storage/migrations/env.py` (async: `connection.run_sync(do_migrations)`), `script.py.mako`, `versions/`. `backend/alembic.ini` has `script_location = src/leadatlas/storage/migrations`. `storage/migrate.py` builds the Alembic `Config` in code so the CLI can run `upgrade`, `downgrade`, `current` without the ini file.
- Constraint naming, set on the shared `MetaData`: `pk_%(table_name)s`, `fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`, `uq_%(table_name)s_%(column_0_N_name)s`, `ck_%(table_name)s_%(constraint_name)s`, `ix_%(table_name)s_%(column_0_N_name)s`. Partial and expression indexes use the explicit names of section 2.
- Revisions are linear and numbered: `0001_initial.py`, `0002_<slug>.py`. One head only.
- `0001_initial` creates `pg_trgm` (`CREATE EXTENSION IF NOT EXISTS`) and every table of section 2 with explicit `op.create_table` / `op.create_index` calls and raw DDL for generated columns. It never calls `metadata.create_all()`. Migration files are exempt from the 300-line guideline.
- Rules: every schema change ships in the same change as its migration **and a working downgrade**; a released migration is never edited; data migrations are separate revisions; the enum checks are regenerated by a migration whenever a `StrEnum` gains a value (a test fails otherwise).
- The application never migrates on start. `leadatlas db upgrade` (and the compose entry point) does. On start, `check_schema_current()` compares the database revision with the head and raises `ConfigError` when they differ.
- Tests create the schema by running `alembic upgrade head` on a fresh database, never by `create_all`, so the migrations are what is tested.

## 12. Retention and privacy

Never stored, with no column that could hold them: reviewer names, avatars, review text; owner names or profiles; raw Google payloads; HTML of crawled pages; plaintext passwords, session tokens or unsubscribe tokens. `attributes` holds only "about" groups. `contact.sources` holds at most 10 page URLs.

`audit_log.details` holds ids, counts, status names and changed setting names only. It never holds contact values, email addresses, secrets, or filter text typed by a user. `actor_label` is a user id, not an email, so deleting a user leaves no personal data behind.

`MaintenanceRepo` (each method is one transaction unless stated, and writes one `audit_log` row):

| Method | Effect |
|---|---|
| `purge_business(business_id) -> bool` | Deletes the business; cascade removes `job_result`, `lead_score`, `business_merge`. Deletes the `website` row and its contacts when no other business has that `website_domain`. `campaign_recipient` rows stay with `business_id` and `contact_id` null. `suppression` is untouched |
| `purge_job(job_id, *, delete_businesses: bool) -> int` | Deletes the job, its cells and results. With `delete_businesses`, first purges every business linked to no other job, in batches of 500 (one transaction per batch). Returns businesses deleted. A `RUNNING` job raises `Conflict` |
| `forget_email(email, *, suppress: bool) -> int` | Deletes every `contact` row with that value (hard delete), recomputes counters, optionally inserts a `suppression` row. Returns rows deleted |
| `sweep(now) -> SweepResult` | Deletes: expired or revoked sessions; `export_file` rows past `expires_at` (their paths are returned in `SweepResult.expired_export_paths` so 07 deletes the files); `site:*` breaker rows not updated for 1 hour; contacts retired more than `retired_contact_retention_days` ago; `geocode_cache` rows older than twice their TTL; `block_event` rows older than 30 days; audit rows older than `audit_retention_days` when that setting is not `None` |
| `reencrypt_secrets() -> int` | Section 9 |

## 13. File layout, exports, mapping

| File | Responsibility |
|---|---|
| `__init__.py` | Public exports only |
| `db.py` | `Database`: engine, session factory, `run`, retry, error translation, `dispose` |
| `tables/base.py` | `Base`, naming convention, enum-check helper |
| `tables/business.py`, `website.py`, `job.py`, `ops.py`, `admin.py`, `outreach.py` | Table classes for 2.1–2.2, 2.3–2.4, 2.5–2.8, 2.9, 2.10, 2.11 |
| `identity.py` | `norm_text`, `fingerprint`, identity keys, lock keys (pure) |
| `merge.py` | Policy table and `merge_business`, `fold_rows` (pure) |
| `cursor.py` | Cursor encode, decode, filter hash (pure) |
| `mappers/business.py`, `website.py`, `job.py`, `lead.py` | Row to model and model to row functions |
| `business_repo.py` | `PgBusinessRepo.upsert`, `get`; delegates `search`, `stream` |
| `lead_query.py` | `LeadFilter` to SQL, sort specs |
| `lead_read.py` | Page query, contact batch loader, stream |
| `website_repo.py` | `PgWebsiteRepo` |
| `job_repo.py`, `cell_repo.py` | `PgJobRepo` (job lifecycle; cells and results) |
| `score_repo.py`, `cache_repos.py`, `reliability_repos.py`, `admin_repos.py`, `outreach_repos.py` | Section 7 |
| `maintenance.py` | Section 12 |
| `secrets.py` | `SecretBox`, key derivation, password hashing |
| `migrate.py`, `migrations/` | Section 11 |

Each file stays under about 300 lines; split by table group when one grows.

Public exports: `Database`, `create_database(settings, clock, rng)`, `Repositories` (a frozen dataclass with one attribute per port), `build_repositories(db, settings, clock, rng)`, the `Pg*Repo` classes, `SecretBox`, `run_migrations`, `check_schema_current`. Only `bootstrap.py` and tests import them. Dependencies added to `pyproject.toml`: `sqlalchemy[asyncio]>=2.0`, `asyncpg`, `alembic`, `cryptography`, `argon2-cffi`.

Mapping layer: repositories accept and return domain models only. Table classes and `Row` objects never leave `storage`. Mappers are explicit pure functions with no I/O, for example `place_to_values(place, phone, kind, domain)`, `row_to_place(row)`, `row_to_phone(row)`, `row_to_profile(row, contacts)`, `row_to_contact(row)`, `row_to_lead(row, contacts_by_website)`, `row_to_job(row)`, `row_to_cell(row)`. Rules: `None` checks use `is None`, never truthiness; arrays become tuples or frozensets; `Place.source` and `Place.fetched_at` are read from `last_source` and `last_seen_at`; `tech is None` iff `pixels IS NULL`; `row_to_job` upgrades `spec` by `spec_version` before `JobSpec.model_validate`.

## 14. Test plan

Database tests run against a **real PostgreSQL reached through `LEADATLAS_TEST_DATABASE_URL`** (default `postgresql+asyncpg://leadatlas:leadatlas@127.0.0.1:5432/postgres`), which is the `db` service of `docker-compose.yml` (`make db-up`). Testcontainers is not used: it needs a running Docker daemon just the same, adds a dependency and a slow start, and CI already has a service container at the same URL.

- Marker `db` on every test that needs the database (registered in `pyproject.toml`). `pytest -m "not db"` runs everything else.
- A session fixture connects with a 2 s timeout. If it fails, each `db` test is skipped with: `PostgreSQL not reachable at <host>:<port>. Start it with "make db-up" (the Docker daemon must be running) or set LEADATLAS_TEST_DATABASE_URL.` and the terminal summary prints the number of skipped database tests. When `CI` or `LEADATLAS_REQUIRE_DB=1` is set, an unreachable database is an error, not a skip.
- The fixture creates a database `leadatlas_test_<8 hex>`, runs `alembic upgrade head`, and drops it at the end (`DROP DATABASE … WITH (FORCE)`). Tables are truncated between tests (`TRUNCATE … RESTART IDENTITY CASCADE`); rollback isolation is not used because concurrency tests need real commits on several connections.
- Pure tests (`identity`, `merge`, `cursor`, mappers, filter builder output) live in `tests/unit/storage/` and need no database. Clock and Rng are fakes.

| Test | Proves |
|---|---|
| `test_norm_text_table` | NFKC, casefold, punctuation to space, Bangla marks kept (table of cases) |
| `test_fingerprint_rules` | Bucket rounding, missing address or location, `None` when both missing, version prefix |
| `test_merge_policy_table` | One parametrised case per row of the section 4 table: old, new, expected value, expected `changed_fields` |
| `test_merge_never_nulls` | Property test: no stored non-null field becomes null for any incoming place |
| `test_merge_keeps_zero_and_false` | `review_count = 0`, `rating = 0.0`, `phone_valid = False` are stored and replace older values |
| `test_merge_stale_observation_fills_only` | An older `fetched_at` fills nulls and overwrites nothing |
| `test_upsert_create_and_noop` | First upsert `created`, full `changed_fields`; identical second upsert returns an empty set, `seen_count = 2` |
| `test_identity_cid_then_place_id` | cid-only, then cid plus place_id, then place_id-only: one row, same id, `first_seen_at` unchanged |
| `test_identity_place_id_rotation` | Same cid with a new place_id: one row, old key in `prior_ids`; the old place_id alone still resolves to it |
| `test_identity_fingerprint_bridge` | Disjoint id kinds with an equal fingerprint join; conflicting ids of one kind do not |
| `test_identity_row_merge` | Two rows linked by a third record: one row left, min `first_seen_at`, results re-pointed, `business_merge` written, `get(old_id)` resolves |
| `test_upsert_without_any_key_raises` | `InvalidInput` |
| `test_concurrent_upsert_same_place` | 20 connections upsert one place at once: one row, exactly one `created`, `seen_count = 20` |
| `test_concurrent_upsert_disjoint_ids` | cid-only and place_id-only records with one fingerprint, at once: one row with both ids |
| `test_website_save_replaces_snapshot` | A second good crawl updates fields, retires unseen contacts, keeps `first_seen_at` of seen ones |
| `test_website_failed_crawl_keeps_contacts` | Blocked, timeout and mismatch crawls change status fields only |
| `test_website_shallow_crawl_cannot_retire` | Fewer pages than the snapshot: unseen contacts stay current |
| `test_website_mismatch_hides_contacts` | Read returns no contacts while the flag is set; they return after a good crawl |
| `test_website_late_result_ignored` | An older `crawled_at` changes nothing |
| `test_get_fresh_ttl` | Boundary at `max_age_s`, the shorter failure TTL, `max_age_s = 0` |
| `test_mx_flags_survive_recrawl` | A re-crawl without MX flags keeps stored `mx_ok` / `mx_fail`; a save with flags swaps them; counters updated |
| `test_job_status_transitions` | `transition`: every allowed and refused pair of the 6.1 table, `False` on a lost race, `prepare_resume`; timestamps; the three CHECK constraints |
| `test_counts_cells_and_detail_candidates` | `get_counts`, `list_cells`, `list_detail_candidates` ordering and recheck TTL, `set_area` once |
| `test_progress_monotonic` | An older progress write is dropped |
| `test_cancel_flag` | Set, read, `Conflict` on a finished job, not cleared by `update_progress`, cleared on resume |
| `test_add_cells_idempotent_ordinals` | Re-adding changes nothing; concurrent adds give distinct ordinals |
| `test_claim_order` | Depth first, then ordinal |
| `test_concurrent_claim_cells` | 8 workers drain 100 cells: every cell claimed exactly once |
| `test_claim_skips_locked` | A cell locked by an open transaction is skipped without waiting |
| `test_finish_cell_guards` | Not running gives `Conflict`; same status is a no-op; `PENDING` releases |
| `test_reset_running_cells`, `test_link_result` | Count returned; new-to-job flag, distance kept when the new one is `None` |
| `test_lead_filters` | One parametrised case per row of 8.3, including the `false` side of every boolean |
| `test_search_query_count` | A page of 200 leads issues exactly 2 statements (3 with a total) |
| `test_keyset_walk_all_sorts` | For each sort and direction, walking pages of 7 over 100 rows with ties and nulls returns each row once, in order |
| `test_keyset_stable_under_writes` | Inserts and deletes between pages cause no duplicate and no gap among untouched rows |
| `test_cursor_tamper_rejected` | Changed payload, changed MAC, other sort, other filter, other key, oversized token: all `InvalidInput` |
| `test_total_cap_and_timeout` | Lower-bound flag above the cap; `None` on timeout; not computed with a cursor |
| `test_stream_server_side` | 5 000 rows streamed in chunks with contacts; early stop releases the connection |
| `test_secret_roundtrip_and_rotation` | Ciphertext differs from plaintext, decrypts, previous key works, re-encrypt, wrong key gives `StorageError` |
| `test_password_hashing` | Argon2id PHC stored, verify, wrong password, unknown user |
| `test_retry_policy` | Injected `40001`, `40P01`, `23505` are retried up to the limit, then `StorageError`; no driver exception leaks |
| `test_purge_business_and_job` | Dependents gone, shared website kept, orphan website removed, suppression and send log kept, audit row written |
| `test_migrations_roundtrip` | `upgrade head`, `downgrade base`, `upgrade head` succeed |
| `test_models_match_migrations` | Alembic `compare_metadata` finds no difference; enum checks equal the current `StrEnum` values |
| `test_spec_version_upgrade` | A stored version-1 `spec` fixture still loads |

## 15. Acceptance criteria

- [ ] Every port of contract 4.6 is implemented with the exact signatures (plus accepted CRs) and passes the shared port tests that also run against the in-memory fakes.
- [ ] All section 14 tests pass against PostgreSQL 16; without a database the suite skips them with the stated message and exits green locally, and fails in CI.
- [ ] No two `business` rows share a `place_id`, `cid` or `data_id` after any test, including the concurrency tests.
- [ ] No upsert or save turns a stored non-null value into null (property test).
- [ ] `first_seen_at` never increases for a business or a contact.
- [ ] A lead page costs 2 statements, 3 with a total, at any page size.
- [ ] `stream()` holds at most one chunk in memory and releases its connection on early exit.
- [ ] No timestamp comes from the database clock; `grep` finds no `now()` or `CURRENT_TIMESTAMP` in `storage/`.
- [ ] No `sqlalchemy` or `asyncpg` type appears in a public signature or escapes as an exception.
- [ ] Secrets are unreadable in a database dump; no secret or contact value appears in logs or `audit_log`.
- [ ] `alembic upgrade head` on an empty database and the full downgrade both succeed; one head.
- [ ] `ruff`, `mypy --strict` and the import-linter contract pass; `storage` imports only `domain` from the project.

## 16. Pitfalls to design against

| Pitfall (source) | Guard |
|---|---|
| Dedup only inside one run, or on the link text (gosom, SherlockMaps) | Global identity on Google ids with unique indexes, section 3 |
| No stable lead id; leads addressed by array index (SherlockMaps) | `uuid` keys; merged ids resolve through `business_merge` |
| Enrichment overwrites good data with null (ghostmap) | Policy table of section 4 and the never-nulls property test |
| Stale values resurrected by a late write | Stale-observation rule; `crawled_at` guard in `save`; monotonic progress |
| Falsy defaults drop `0`, `""`, `false` | `is None` only; dedicated test |
| Read-modify-write races on counters and breaker state | `col = col + n` updates, `BreakerStore.mutate` under a row lock, `RateStore.reserve` in one statement |
| State lost on restart; jobs stuck "working" (gosom web, SherlockMaps) | Everything in PostgreSQL; `list_unfinished`, `reset_running_cells` |
| Abandoned cells counted as done | `finish_cell` only moves a `RUNNING` cell; resume resets `RUNNING` to `PENDING` |
| Split recorded but children lost | Children are added before the parent is marked `SPLIT` (6.2) |
| Cancel flag overwritten by completion (SherlockMaps) | `cancel_requested` is its own column; only `request_cancel` and a resume write it |
| Businesses without a website dropped | `website_kind` is stored; no row requires a website |
| A failed crawl wipes earlier contacts | Status-only saves; contacts are retired only by an equally deep good crawl |
| A failed check read as "does not exist" | `succeeded = false` changes no flag and is cached as such |
| Whole store rewritten per change; history trimmed to 500 rows | Row-level writes; the send log and audit log are never trimmed implicitly |
| Bulk reads silently clamped | `stream()` has no limit; a capped total is flagged as a lower bound |
| Plaintext SMTP password | Fernet at rest, `SecretStr` in memory |
| Reviewer and owner personal data stored | No columns for them (section 12) |
| Stored JSON breaks when a frozen model changes | `spec_version` and mapper upgrades |
| Oversized input in text search | `q` capped at 100 characters, escaped, statement timeout |

## 17. Contract change requests and settings

**Resolved — see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md).** CR-1 and CR-2 accepted. CR-3: `list_cells` accepted, `count_cells` merged into `get_counts` (06 CR-4), `requeue_cells` rejected (superseded by `prepare_resume`). CR-4 rejected in favour of `MailCheckApplier` + `save`. CR-5: `ScoreRepo`, `GeocodeCache` (renamed from `GeocodeCacheRepo`), `HealthRepo` (06 shape), `ExportRepo`, `MaintenanceRepo`, `ScoreProfileRepo` accepted; `MxCacheRepo` and `RateStore` rejected for v1; user, session, audit, settings, proxy and outreach repositories deferred to 08/10. CR-6 accepted with `set_status` replaced by `transition`. Notes: `cid` from `data_id` (spike S1) accepted in 02; scores are job-independent; children before `SPLIT`; one orchestrator per job; `mismatch` stays per domain but a mismatched profile is never reused (04 §17). The freshness TTL is named `website_failure_ttl_s` everywhere.

Settings (prefix `LEADATLAS_`, in 01 §7.5; `website_failure_ttl_s` in 01 §7.4):

| Setting | Default | Use |
|---|---|---|
| `db_pool_size` / `db_max_overflow` | 10 / 5 | Engine pool |
| `db_statement_timeout_ms` | 15 000 | Per statement |
| `db_lock_timeout_ms` | 5 000 | Lock waits; expiry is retried |
| `db_retry_attempts` | 3 | Retries after the first try |
| `db_stream_chunk_rows` | 500 | Server-side cursor chunk |
| `lead_count_cap` | 10 000 | Exact totals up to this value |
| `website_failure_ttl_s` | 86 400 | Freshness of a non-conclusive crawl |
| `retired_contact_retention_days` | 90 | Sweep |
| `audit_retention_days` | 365 (`None` = keep) | Sweep |
| `secret_key_previous` | empty | Key rotation |
| `LEADATLAS_TEST_DATABASE_URL`, `LEADATLAS_REQUIRE_DB` | see section 14 | Tests only, not part of `Settings` |
