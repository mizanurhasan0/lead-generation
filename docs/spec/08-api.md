# 08. HTTP API

Scope: `backend/src/leadatlas/api/` (FastAPI). Phase 2; outreach routers are Phase 3.
Depends on: [01-contracts.md](01-contracts.md) (normative, section 8 lists the surface), [05-storage.md](05-storage.md), [06-jobs-reliability.md](06-jobs-reliability.md), [07-export-cli.md](07-export-cli.md), [10-outreach.md](10-outreach.md).

## 0. How this file fits the sibling specs

| # | Fact taken from a sibling spec | Used in |
|---|---|---|
| S1 | 05 section 8.1: `PageRequest(limit, cursor, with_total)`, `Page[T](items, next_cursor, total, total_is_lower_bound)`, `LeadFilter`, `LeadSort`. Cursors are signed; a bad cursor raises `InvalidInput` | 3.1, 3.4 |
| S2 | 05 section 7: `UserRepo`, `SessionRepo`, `AuditRepo`, `ExportRepo`, `SettingsRepo`, `ProxyRepo`, `HealthRepo`; password hashing and equal-timing verification live in `UserRepo.verify_password`; secrets are encrypted by `SecretBox` | 2, 9.2 |
| S3 | 06: `JobService` has `estimate`, `create`, `cancel`, `resume` and is the only write entry point; reads use `JobRepo.get` / `JobRepo.list`. `build_container(settings, role="api")` gives `job_service`, `health_service`, repositories, `queue`, `JobSignals` | 3.3, 9 |
| S4 | 06 section A8 is **normative for SSE behaviour** (signals, events, payloads). Section 5 here restates it and adds auth, limits and headers only | 5 |
| S5 | 06 section B6 defines the health components; 10 owns outreach models and `SmtpSettingsService` | 3.7, 7.1, 8 |

Where this file needs something those specs do not provide, it is a change request in section 14.

## 1. Principles

1. **Thin routers.** A route function does four things: validate input (Pydantic), authorise (dependencies), call one `jobs` or repository method, map the result or the domain error to a response. No loops over leads, no scoring, no SQL, no file parsing rules.
2. **Versioned prefix** `/api/v1`. Breaking changes need `/api/v2`; additions (new optional fields, new endpoints) do not.
3. **OpenAPI is the frontend contract.** Frontend types are generated from it, never hand-written. Therefore every route declares `response_model` (or `status_code=204` with no body), every error status it can return, and a stable `operation_id`.
4. **Domain models on the wire.** Where the wire shape equals a domain model (`JobSpec`, `Job`, `Progress`, `PlanEstimate`, `LeadView`, `Cell`), the domain model is the schema. API-only shapes live in `api/schemas/`.
5. **Safe by default**: authentication on, bound to loopback, CORS allow-list, no secret ever serialised.
6. **Wire conventions**: JSON, UTF-8; `snake_case` fields; enums as lower-case strings; ids as UUID strings; timestamps ISO 8601 UTC with `Z`; unknown is `null` (never omitted, never a sentinel string); request models use `extra="forbid"`.

## 2. Authentication and authorisation

### 2.1 Decision: server-side session in a cookie

| Option | Verdict |
|---|---|
| **Opaque session id in an HttpOnly cookie, session row in PostgreSQL** | **Chosen** |
| Bearer token (JWT) kept by the frontend | Rejected |

Reasons: the only client is our own browser dashboard on the same site; an HttpOnly cookie cannot be read by injected script, while a bearer token must live in JavaScript-reachable storage; a server-side row gives immediate revocation (logout, user deleted, password changed) with no signing-key or token-expiry design; `EventSource` (SSE) cannot set an `Authorization` header but sends cookies. The CLI does not use HTTP. API keys for external automation are out of scope for v1.

### 2.2 Users and passwords

- Roles: `UserRole.ADMIN`, `UserRole.MEMBER`. All members share one workspace: every authenticated user can read all jobs and leads.
- Email is normalised (trimmed, lower-cased), max 254 characters, unique.
- Password: 12..128 characters, must differ from the email; no composition rules. The upper bound is a hashing DoS guard.
- Hashing: Argon2id, implemented in storage (05 section 9). The API calls `UserRepo.verify_password(email, SecretStr)` and `UserRepo.create` / `set_password`; it never touches a hash. A user with `is_active = false` cannot log in and their sessions are revoked.
- **Bootstrap**: there is no self-registration and no default account. The first admin is created with `leadatlas user create --role admin` (07). With zero users every login fails like any wrong password.

### 2.3 Session

| Item | Rule |
|---|---|
| Token | 32 random bytes, base64url, sent only in the cookie. The database stores `token_hash` = hex SHA-256 of the token, never the token |
| Cookie | `leadatlas_session`; `HttpOnly`; `SameSite=Lax`; `Path=/`; `Secure` when `cookie_secure` is true (default: true iff every entry of `cors_origins` is `https`); `Max-Age` = remaining absolute lifetime |
| Row | 05 `session` table: `token_hash`, `user_id`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at`, `ip`, `user_agent` (cut to 200) |
| Idle expiry | `session_idle_ttl_s` (12 h) since `last_seen_at`. `last_seen_at` is written at most once per 60 s |
| Absolute expiry | `session_absolute_ttl_s` (14 days) since `created_at`; stored as `expires_at` at creation |
| Logout | `SessionRepo.revoke`, clear the cookie |
| Revocation | Deleting or deactivating a user, or changing a password, calls `SessionRepo.revoke_all(user_id)` |
| Fixation | Login always creates a new token; a session presented with the login request is revoked |

`get_current_user` dependency: read cookie → hash → `SessionRepo.get_valid(token_hash)` (not revoked, not past `expires_at`) → idle check against `last_seen_at` → load user, require `is_active` → `touch` (throttled). Any failure is `401 unauthorized` with the cookie cleared.

### 2.4 CSRF defence (required because auth is a cookie)

Three layers, all enforced:

1. `SameSite=Lax` cookie: not sent on cross-site `POST`/`PUT`/`DELETE`.
2. **Session-bound token.** `csrf_token = base64url(HMAC-SHA256(csrf_key, session_token))`, where `csrf_key` is derived from `secret_key` by HKDF with `info=b"api.csrf.v1"`. It needs no storage column, is unique per session, and dies with the session. It is returned in the body of `POST /auth/login` and `GET /auth/me`. Every request with a method other than `GET`, `HEAD`, `OPTIONS` must send it in the header `X-CSRF-Token`; comparison is constant-time. Missing or wrong → `403 csrf_failed`.
3. **Origin check** on the same methods: if an `Origin` header is present it must be in `cors_origins`; else → `403 csrf_failed`. `POST /auth/login` has no session yet, so it relies on this check plus the JSON-only rule below.

Unsafe methods accept only `Content-Type: application/json` (or `multipart/form-data` on the one import endpoint); anything else is `415 unsupported_media_type`. This removes HTML-form posts as a vector. `GET` endpoints never change state.

### 2.5 Login rate limiting

| Limit | Default | Mechanism | Effect |
|---|---|---|---|
| Failures per account | `login_max_failures_per_email` = 5 | 05 columns `app_user.failed_logins` and `locked_until`: each failure increments; at the limit `locked_until = now + login_window_s` and the counter resets; a success resets it | `429 rate_limited` with `Retry-After` while locked |
| Failures per IP | `login_max_failures_per_ip` = 20 per `login_window_s` | In-process sliding window keyed by client IP (lost on restart, which is acceptable for one API process) | same |
| Window / lock time | `login_window_s` = 900 | | |

Rules: both limits are checked **before** password verification, and a locked account is not verified at all. Unknown email, wrong password and inactive user return the identical `401 unauthorized` ("Invalid email or password"); equal timing for an unknown email is provided by `verify_password` (05). A lock is never revealed for an unknown email: unknown emails are limited by the IP window only. Client IP is `request.client.host`; `X-Forwarded-For` is honoured only when the peer is in `trusted_proxies` (default empty). Updating the counter and lock needs CR1.

### 2.6 Role matrix

`PUBLIC` = no session. `MEMBER` = any authenticated user. `ADMIN` = admin only (a member gets `403 forbidden`).

| Area | PUBLIC | MEMBER | ADMIN only |
|---|---|---|---|
| Auth | `POST /auth/login` | `POST /auth/logout`, `GET /auth/me` | — |
| Health | `GET /health` | `/health/breakers`, `/health/canary`, `/health/parser` | — |
| Jobs, leads | — | all | — |
| Exports | — | create; read and download **own** exports | read and download any export |
| Outreach | — | templates, campaigns (incl. start, cancel), list/add/import suppressions | `DELETE /suppressions/{id}` |
| Settings | — | `GET /settings/scoring` | everything else under `/settings`, all of `/users` |

## 3. Endpoints

Paths are relative to `/api/v1`. Every endpoint can also return `401 unauthorized` (unless PUBLIC), `403 csrf_failed` (unsafe methods), `422 validation_error`, `429 rate_limited`, `500 internal`, `503 service_unavailable`; the tables list only the additional ones.

### 3.1 Pagination, sorting, limits

- Keyset pagination from 05. Query: `limit` (int, 1..200, default 50), `cursor` (opaque signed string, max 1,024 chars, omitted for the first page), `with_total` (bool, default false, honoured only on the first page).
- Response of every paged endpoint is `Page[T]` as defined in 05: `{"items": [...], "next_cursor": string | null, "total": int | null, "total_is_lower_bound": bool}`. `next_cursor: null` means the end; `total` is `null` unless requested and available.
- A cursor is valid only with the same filter and sort it was issued for; a bad cursor is `422 validation_error` with `details.fields[0].loc = "query.cursor"`.
- Sorting is an enumerated `sort` parameter per endpoint, never a free column name. A cursor signed with a rotated key is rejected the same way and the client restarts paging.

### 3.2 Auth

| Method, path | Auth | Request | Response | Extra status | Notes |
|---|---|---|---|---|---|
| `POST /auth/login` | PUBLIC | `LoginIn {email: str, password: str (1..128)}` | `200 SessionOut` + `Set-Cookie` | `401`, `429` | 2.5; audit `auth.login` / `auth.login_failed` |
| `POST /auth/logout` | MEMBER | — | `204` | — | Idempotent for a valid session |
| `GET /auth/me` | MEMBER | — | `200 SessionOut` | — | Called by the frontend on load to obtain the CSRF token |

`SessionOut {user: UserOut, csrf_token: str, expires_at: datetime}`; `UserOut {id, email, role, created_at, last_login_at: datetime | null}`.

### 3.3 Jobs

| Method, path | Auth | Request | Response | Extra status | Notes |
|---|---|---|---|---|---|
| `POST /jobs/estimate` | MEMBER | `JobSpec` | `200 PlanEstimate` | `422 location_not_found` | Persists nothing. Limited to `estimate_rate_per_min` (10) per user because it may geocode |
| `POST /jobs` | MEMBER | `JobSpec` | `201 Job` + `Location` | `422 location_not_found` | `JobService.create(spec, user.id)`; audit `job.create` |
| `GET /jobs` | MEMBER | `limit`, `cursor` | `200 Page[Job]` | — | Newest first |
| `GET /jobs/{id}` | MEMBER | — | `200 Job` | `404` | |
| `POST /jobs/{id}/cancel` | MEMBER | — | `202 Job` | `404`, `409 conflict` | Cooperative: the returned job may still be `RUNNING`; `409` when already terminal |
| `POST /jobs/{id}/resume` | MEMBER | — | `202 Job` | `404`, `409 conflict` | Allowed from `PARTIAL`, `FAILED`, `CANCELLED`; `409` otherwise |
| `GET /jobs/{id}/events` | MEMBER | header `Last-Event-ID` | `200 text/event-stream` | `404`, `429` | Section 5 |
| `GET /jobs/{id}/cells` | MEMBER | — | `200 JobCellsOut {items: [CellRecord]}` | `404` | For the coverage map. `JobRepo.list_cells(job_id)` (05 CR-3). Not paged: a job has at most `max_cells` × keywords rows (8,000) of about 200 bytes |

`JobSpec` validation is the domain model's (keywords 1..20 of 2..120 chars, radius 100..200,000 m, and so on); the API adds `name` 1..120 chars and `max_duration_s` 60..86,400. `CellRecord` is the 05 model (`keyword`, `cell`, `status`, `attempts`, `found`, `new`, `claimed_at`, `finished_at`). `GET /jobs` and `GET /jobs/{id}` read through `JobRepo.list` / `JobRepo.get`; all writes go through `JobService`.

### 3.4 Leads

| Method, path | Auth | Request | Response | Extra status | Notes |
|---|---|---|---|---|---|
| `GET /leads` | MEMBER | filter params below, `sort`, `limit`, `cursor` | `200 Page[LeadView]` | — | `BusinessRepo.search` |
| `GET /leads/{id}` | MEMBER | — | `200 LeadView` | `404` | `distance_m` and `in_area` are `null` (no job context) |
| `GET /jobs/{id}/leads` | MEMBER | same params except `job_id` | `200 Page[LeadView]` | `404` | Same as `GET /leads` with `job_id` fixed; `distance_m`, `in_area` filled |

Filter parameters (all optional; an absent parameter means "no filter"; booleans are tri-state). The same fields, as a JSON object `LeadFilterIn`, are the `filter` of `POST /exports` and of campaign creation, so one Pydantic model serves query and body.

| Parameter | Type and validation | `LeadFilter` field (05) |
|---|---|---|
| `q` | string 2..100 | `q`: text match on name, category, address |
| `job_id` | UUID | `job_id` |
| `country` | ISO alpha-2 | `country` |
| `city` | string ≤ 100 | `city` |
| `category` | string ≤ 120 | `category` |
| `has_phone` | bool | `has_phone` |
| `phone_type` | repeatable `PhoneLineType` | `phone_line_type` (any of) |
| `has_email` | bool | `has_email` |
| `email_verified` | bool | `has_verified_email` |
| `has_website` | bool | `has_website` |
| `website_kind` | repeatable `WebsiteKind` | `website_kind` (any of) |
| `has_social` | bool | `has_social` |
| `has_pixel` | bool | `has_pixels` |
| `pixel` | repeatable `Pixel` | `pixels` (any of) |
| `cms` | repeatable `Cms` | `cms` (any of) |
| `min_rating` | float 0..5 | `min_rating` |
| `min_reviews` | int ≥ 0 | `min_reviews` |
| `min_score` | int 0..100 | `min_score` |
| `score_profile` | string ≤ 40 | `score_profile` (profile used for `score`, `min_score` and the score sort) |
| `in_area` | bool | `in_area`; requires `job_id`, else `422` |
| `bbox` | `min_lat,min_lng,max_lat,max_lng` | `bbox` (map view) |
| `seen_after` | datetime | `seen_after` |
| `sort` | `LeadSort`: `score`, `distance`, `rating`, `review_count`, `last_seen` (default), `name` | `sort`; `distance` requires `job_id` |
| `descending` | bool | `descending`; absent = the sort's default direction |

A repeatable parameter with no value is "no filter" (the router passes `None`, never an empty set); at most 12 values. `LeadFilter.business_ids` is not a query parameter; it exists in `LeadFilterIn` bodies only (export or campaign of a selection, 1..1000 ids). The router builds `LeadFilter` from `LeadFilterIn` field by field; domain validation errors become `422`.

"Best email" for clients is defined once (07 section 2.2: official first, then confidence, then value). The frontend must use that rule and no other when it shows a single email per row.

### 3.5 Exports

| Method, path | Auth | Request | Response | Extra status | Notes |
|---|---|---|---|---|---|
| `POST /exports` | MEMBER | `ExportIn {filter: LeadFilterIn, format: ExportFormat, profile: ExportProfile = compact}` | `202 ExportOut` + `Location` | `429` | Creates the record, enqueues `run_export` with `dedup_key="run_export:<id>"` (06, 07 6.2). At most `export_max_active_per_user` (2) pending or running exports per user; audit `export.create` |
| `GET /exports/{id}` | owner or ADMIN | — | `200 ExportOut` | `404` | Poll every 2 s until `ready` or `failed` |
| `GET /exports/{id}/download` | owner or ADMIN | — | `200` file stream | `404`, `409 conflict` (not ready or failed), `410 gone` (expired) | 6.6; audit `export.download` |

`ExportOut {id, status, format, profile, rows: int | null, size_bytes: int | null, sha256: str | null (07 CR1), error: str | null, created_at, finished_at: datetime | null, expires_at: datetime | null, download_path: str | null}`. `download_path` is set only when `status == ready`. A non-owner member gets `404`, not `403`, so ids cannot be probed.

### 3.6 Settings and users

| Method, path | Auth | Request | Response | Extra status | Notes |
|---|---|---|---|---|---|
| `GET /settings/smtp` | ADMIN | — | `200 SmtpSettingsOut` | — | Never contains the password |
| `PUT /settings/smtp` | ADMIN | `SmtpSettingsIn` | `200 SmtpSettingsOut` | — | Section 7.1; audit `settings.smtp.update` |
| `POST /settings/smtp/test` | ADMIN | — | `200 SmtpTestOut {ok: bool, verified_at: datetime | null, error: str | null}` | `409 conflict` (SMTP not configured) | `SmtpSettingsService.send_test` (10): sends to the stored `test_recipient`, sets `verified_at` on success; 5 per minute per user |
| `GET /settings/scoring` | MEMBER | — | `200 ScoringSettingsOut` | — | Members need profile names for the search form |
| `PUT /settings/scoring` | ADMIN | `ScoringSettingsIn` | `200 ScoringSettingsOut` | `409` (built-in profile edited) | 7.2 |
| `GET /settings/proxies` | ADMIN | — | `200 ProxySettingsOut` | — | URLs masked |
| `PUT /settings/proxies` | ADMIN | `ProxySettingsIn` | `200 ProxySettingsOut` | — | 7.3 |
| `GET /users` | ADMIN | `limit`, `cursor` | `200 Page[UserOut]` | — | |
| `POST /users` | ADMIN | `UserCreateIn {email, password, role}` | `201 UserOut` | `409 conflict` (email exists) | Password rules 2.2; audit `user.create` |
| `DELETE /users/{id}` | ADMIN | — | `204` | `404`, `409 conflict` | `409` when deleting yourself or the last admin; deletes sessions; audit `user.delete` |

01 section 8 writes `GET/POST/DELETE /users`; the delete path is `/users/{id}`, as for suppressions below.

### 3.7 Outreach (Phase 3; models from 10)

| Method, path | Auth | Response | Extra status | Notes |
|---|---|---|---|---|
| `GET /templates` | MEMBER | `200 Page[Template]` | — | |
| `POST /templates` | MEMBER | `201 Template` | `422` (template fails sandbox validation or lacks the unsubscribe placeholder) | |
| `PUT /templates/{id}` | MEMBER | `200 Template` | `404`, `422` | Full replacement |
| `DELETE /templates/{id}` | MEMBER | `204` | `404`, `409` (used by an unfinished campaign) | |
| `GET /campaigns` | MEMBER | `200 Page[Campaign]` | — | Newest first |
| `POST /campaigns` | MEMBER | `201 Campaign` | `404` (template), `422` | Body carries `template_id`, `filter: LeadFilterIn`, caps, `test_mode`; creates a draft, sends nothing |
| `GET /campaigns/{id}` | MEMBER | `200 Campaign` | `404` | Includes per-status recipient counts |
| `POST /campaigns/{id}/start` | MEMBER | `202 Campaign` | `404`, `409` (not a draft, SMTP not configured, compliance precondition missing) | Audit `campaign.start` |
| `POST /campaigns/{id}/cancel` | MEMBER | `202 Campaign` | `404`, `409` | Audit `campaign.cancel` |
| `GET /suppressions` | MEMBER | `200 Page[Suppression]` | — | Query `q` (prefix match), `limit`, `cursor` |
| `POST /suppressions` | MEMBER | `201 Suppression` | `409` (exists) | Body `{value: email or domain, reason: str ≤ 200}` |
| `DELETE /suppressions/{id}` | ADMIN | `204` | `404` | Removing a do-not-contact entry is compliance-sensitive; audit `suppression.delete` |
| `POST /suppressions/import` | MEMBER | `200 SuppressionImportOut {added, skipped_existing, invalid}` | `413`, `415` | `multipart/form-data`, one file, `.csv`, `.txt` or `.xlsx`, at most `import_max_bytes` (10 MiB); parsing lives in `outreach`; audit `suppression.import` |

### 3.8 Health

| Method, path | Auth | Response | Notes |
|---|---|---|---|
| `GET /health` | PUBLIC (more with a session) | `200 HealthOut` or `503 service_unavailable` | Section 8 |
| `GET /health/breakers` | MEMBER | `200 BreakersOut` | 06 B6 `breakers` component: the three Google/Nominatim targets always, plus open `site:*` count and the 20 most recent; each `{target, state, last_cause, retry_after_s, multiplier, opened_at}` |
| `GET /health/canary` | MEMBER | `200 CanaryOut` | 06 B6 `canary` component: last run per mode (`outcome`, `started_at`, `reasons`, `next_due_at`) and the latest runs from `HealthRepo` |
| `GET /health/parser` | MEMBER | `200 ParserHealthOut` | 06 B6 `parser` component: per-field fill rate and fallback ratio over 24 h, last `format_changed` time |

## 4. Error model

Every non-2xx response, from any layer (routers, dependencies, middleware, the framework's own 404/405), has exactly this body:

```json
{"error": {"code": "validation_error", "message": "Request validation failed", "details": {"fields": [{"loc": "body.keywords.0", "msg": "String should have at least 2 characters", "type": "string_too_short"}], "request_id": "9f1c…"}}}
```

`ErrorResponse {error: ErrorBody {code: ErrorCode, message: str, details: dict | null}}`. `ErrorCode` is a `StrEnum` so the frontend gets a closed union. `message` is a fixed English sentence per situation, safe to show. `details.request_id` is always present; the same id is in the `X-Request-ID` response header and in the logs.

| `code` | HTTP | When |
|---|---|---|
| `validation_error` | 422 | Body, query, path or header failed validation; malformed JSON; bad cursor; `InvalidInput` |
| `location_not_found` | 422 | `LocationNotFound` from the geocoder |
| `invalid_host` | 400 | `Host` header not in `allowed_hosts` |
| `unauthorized` | 401 | No, unknown or expired session; wrong credentials |
| `forbidden` | 403 | Authenticated but the role is insufficient |
| `csrf_failed` | 403 | Missing or wrong `X-CSRF-Token`, or `Origin` not allowed |
| `not_found` | 404 | Unknown route or resource; `NotFound`; resource hidden from this user |
| `method_not_allowed` | 405 | |
| `conflict` | 409 | `Conflict`: state does not allow the action; uniqueness violation |
| `gone` | 410 | Export file expired |
| `payload_too_large` | 413 | Body over the limit |
| `unsupported_media_type` | 415 | Wrong `Content-Type` on an unsafe method or import |
| `rate_limited` | 429 | Login, estimate, SMTP test, SSE or export limits; carries `Retry-After` |
| `internal` | 500 | Any unhandled exception; `ConfigError`; `FormatChanged` reaching the API |
| `service_unavailable` | 503 | `StorageError`, `QueueError`, database unreachable |

Exception handlers (`api/errors.py`), registered once in the app factory:

| Raised | Handler result |
|---|---|
| `RequestValidationError` | `validation_error`; `details.fields` = list of `{loc, msg, type}` with `loc` joined by dots. The offending **input value, `ctx` and `url` are dropped** so scraped or secret values are never echoed |
| `StarletteHTTPException` (404, 405, …) | Mapped by status to the code above |
| `LeadAtlasError` subclasses | Per the table; the exception text is used as `message` only for `NotFound`, `Conflict`, `InvalidInput`, `LocationNotFound` (their messages are written by us for users) |
| `ApiError(code, message, details, headers)` | The API's own exception for auth, CSRF, rate limits |
| `Exception` | `internal`, message "Internal error". The traceback goes to the log with the request id; **nothing** from the exception reaches the body |

Pure ASGI middleware (body limit, host check) builds the same envelope with a shared helper `error_response(code, message, details, status, headers)`.

## 5. Server-sent events: `GET /jobs/{id}/events`

### 5.1 Data source

Behaviour is normative in 06 section A8; this section must not diverge from it. In short: the job row is the source of truth. The API process holds one `JobSignals` listener (Postgres `NOTIFY` as a wake-up) and each stream subscribes to its job. On a `progress` or `status` signal, a resync notice, or a timeout (`sse_poll_interval_s` = 2 s while the listener is down, 15 s while healthy), the handler re-reads the job row with `JobRepo.get` and emits what changed. `cell` and `block` signals are forwarded as received and are best-effort. Polling and signalling therefore produce identical `progress` and `done` events, and a lost notification costs at most one interval.

### 5.2 Events

Wire format per event: `event: <name>`, `id: <n>`, `data: <one-line JSON>`, blank line. `id` is `progress.updated_at` in epoch milliseconds.

| Event | `data` | Emitted |
|---|---|---|
| `snapshot` | `{"job": Job}` | First event on every connection, reconnection and resync |
| `progress` | `{"status": JobStatus, "progress": Progress}` | `progress.updated_at` or `status` changed; at most once per second per job |
| `cell` | `{"cell_id", "keyword", "status": CellStatus, "found": int, "new": int, "depth": int, "saturated_unsplit": bool}` | After each finished cell |
| `block` | `{"target": str, "kind": BlockKind | null, "retry_after_s": float | null, "waiting": bool}` | On a block signal and when a wait starts or is refused |
| `done` | `{"status": JobStatus, "stop_reason": StopReason | null, "error": str | null}` | Terminal status; the server then closes the stream |

A status change (for example `pending` → `running`) is carried by `progress.status`; there is no separate status event. `BlockSignal.detail` is never forwarded (it can hold remote text). `done.error` is our own short error text (06), not a remote body.

### 5.3 Connection behaviour

1. Authenticate (session cookie; `EventSource` needs `withCredentials: true` when cross-origin). Unknown job → `404` as a normal JSON error before the stream starts.
2. Response headers: `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-store`, `X-Accel-Buffering: no`. First line: `retry: 3000`.
3. Send `snapshot`. If the job is already terminal, send `done` and close.
4. **Reconnection with `Last-Event-ID`**: no replay log exists (06). The header is accepted and validated (digits, at most 16), and the server always answers with a fresh `snapshot`, which supersedes anything missed. If the header equals the current `progress.updated_at` and the job is not terminal, the snapshot is still sent (clients treat it as idempotent). Clients that need exact cell state after a gap refetch `GET /jobs/{id}/cells`.
5. **Heartbeat**: a comment line `: ping` after `sse_heartbeat_s` (15 s) without output.
6. Each wake-up: check `request.is_disconnected()`; every 60 s re-validate the session (revoked or expired → close).
7. Close after `sse_max_lifetime_s` (3,600 s); the client reconnects.
8. **Limits**: `sse_max_streams_per_user` (4) and `sse_max_streams_total` (50) concurrent streams; over the limit → `429 rate_limited` before the stream starts. Counters are released in a `finally` block. A subscriber whose bounded queue overflowed is resynced with a `snapshot`, not disconnected.
9. On application shutdown all streams end promptly (a shared shutdown event wakes every stream).

## 6. Security

### 6.1 Network exposure

| Item | Rule |
|---|---|
| Bind | `bind_host` default `127.0.0.1`, `bind_port` default 8000. Binding elsewhere is an explicit setting; with a non-loopback bind and `cookie_secure` false the app logs a startup warning |
| Host header | Must match `allowed_hosts` (default `localhost`, `127.0.0.1`, `[::1]`, with or without port) → else `400 invalid_host`. Defends a loopback service against DNS rebinding |
| CORS | `allow_origins = cors_origins` (default `["http://localhost:3000"]`), `allow_credentials = True`, methods `GET, POST, PUT, DELETE`, headers `Content-Type, X-CSRF-Token, Last-Event-ID`, expose `X-Request-ID, Retry-After, Content-Disposition`. A `*` entry, or an entry that is not an exact origin, is a `ConfigError` at startup |
| API docs | `/api/docs` and `/api/openapi.json` are served only when `api_docs_enabled` (default false) |

### 6.2 Response headers (all responses)

`X-Content-Type-Options: nosniff`; `X-Frame-Options: DENY`; `Referrer-Policy: no-referrer`; `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'` (relaxed only for `/api/docs`); `Cache-Control: no-store`; `Strict-Transport-Security: max-age=31536000` when `cookie_secure`; `X-Request-ID`.

### 6.3 Input limits

| Limit | Value |
|---|---|
| JSON body | `max_body_bytes` = 1 MiB, enforced on `Content-Length` and on the streamed byte count → `413` |
| Import upload | `import_max_bytes` = 10 MiB |
| Strings | Every string field has an explicit `max_length`; default 200 where this file names none |
| Collections | Every list field has `max_length`; repeatable query parameters ≤ 12 |
| Path ids | Typed `UUID`; anything else is `422` |
| Unknown fields | Rejected (`extra="forbid"`), so a typo is an error and not a silently dead option |

### 6.4 Secrets

- Secrets are stored encrypted (`SecretBox`, 05 section 9) and are **write-only** through the API: no response model has a field that can hold a secret value. Responses carry `password_set: bool` or a masked form.
- Proxy URL mask: `scheme://***:***@host:port` when credentials exist, else the URL without path; built from parsed parts, never by regex over the string.
- Logs and audit entries never contain passwords, session tokens, CSRF tokens, cookies, proxy credentials, or request bodies of `/auth/*`, `/users`, `/settings/*`.
- A test walks the OpenAPI schema and fails if any response schema contains a property named `password`, `secret`, `token` (other than `csrf_token`) or with `format: password`.

### 6.5 Audit log

One entry per sensitive action, written in the same request with `AuditRepo.add` (05 `audit_log`): `{at, actor_user_id | null, actor_label, action, target_type, target_id | null, ip, details}`. `details` holds only non-secret facts and the request id (for example `{"format": "csv", "request_id": "…"}`, `{"changed": ["host", "password"]}`), never contact values or anything taken from scraped data (05 section 12).

Actions: `auth.login`, `auth.login_failed`, `auth.logout`, `user.create`, `user.delete`, `settings.smtp.update`, `settings.smtp.test`, `settings.scoring.update`, `settings.proxies.update`, `job.create`, `job.cancel`, `job.resume`, `export.create`, `export.download`, `campaign.start`, `campaign.cancel`, `suppression.delete`, `suppression.import`, `webhook.create`, `webhook.delete`.

### 6.6 Export download

1. Authorise: owner or admin, else `404`.
2. Status: `ready` → continue; `pending`/`running`/`failed` → `409`; `expired` → `410`.
3. Path: the stored `record.path` (the export writes `<id>.<sha256>.<ext>`, [07](07-export-cli.md) §6.2), never anything from the request; resolve it and assert the parent is `export_dir`. A missing file → mark the record `expired`, return `410`.
4. Stream in 64 KiB chunks with `Content-Type` (`text/csv; charset=utf-8`, `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `application/x-ndjson`), `Content-Length`, `Content-Disposition: attachment; filename="<name from 07 6.2>"` (ASCII, `[a-z0-9.-]` only, so no header injection), `X-Checksum-Sha256`.
5. No range requests in v1.

## 7. Settings endpoints: semantics

Runtime settings (SMTP, scoring profiles, proxies) are rows in the database edited here. Process settings (`LEADATLAS_*` environment variables) are not editable over HTTP. Every `PUT` is a full replacement of that settings document and returns the stored result. There are no endpoints that accept values and ignore them.

### 7.1 SMTP

Fields and rules are owned by 10 (`SmtpAccount`, `SmtpSettingsService`: get, update, send test). The router only calls that service. Wire rules fixed here:

- `GET` returns the account without any password field, plus `password_set: bool`. Before the first `PUT` it returns defaults with `enabled: false`, `password_set: false`.
- `PUT` `password`: field omitted or `null` → keep the stored password; non-empty string → replace. Changing a connection field clears the verification (10 section 3.1).
- `POST /settings/smtp/test` returns `ok`, `verified_at` and an `error` drawn from 10's closed classification, never the server's raw reply.

### 7.2 Scoring profiles

`ScoringSettingsOut {profiles: [ScoringProfileOut {name, description, builtin: bool, weights: {str: int}}], default_profile: str}`. `ScoringSettingsIn {profiles: [ScoringProfileIn {name (slug, 1..40), description (≤ 200), weights}], default_profile}` lists **custom** profiles only. Built-in profiles (03) are always returned and cannot be changed or shadowed (`409`). Weight keys must be the part names defined in 03 and values −100..100, else `422`. `default_profile` must name an existing profile. Removing a custom profile that a stored job references is allowed; the job keeps its stored scores.

### 7.3 Proxies

`ProxySettingsIn {proxies: [ProxyIn {id: UUID | null, url: str | null, label: str (1..60), enabled: bool}]}` (max 50). `ProxySettingsOut {proxies: [ProxyOut {id, label, scheme, url_masked, enabled, has_credentials: bool, last_ok_at: datetime | null}]}`.

- A new proxy has `id: null` and a `url`. An existing proxy is kept by sending its `id` with `url: null` (the stored URL stays) or replaced by sending `id` and a new `url`. Stored proxies missing from the list are deleted.
- Validation (`422`): scheme in `http`, `https`, `socks5` (05 `proxy.scheme`); unique `label`; host and port present; **SOCKS5 with credentials is rejected** (Chrome cannot use it); `label` must not contain `@` or `://` (labels are shown in logs).
- Stored through `ProxyRepo` (URL encrypted). The pool is rebuilt at process start (06), so changes apply after the worker restarts; the response of `PUT` says so in `restart_required: true`.

### 7.4 Users

Create and delete only (3.6). There is no role or password change endpoint in v1 (CR5); passwords are reset with `leadatlas user set-password`. The last admin cannot be deleted.

## 8. Health endpoints

All four are read-only projections produced by `health_service` (06 B6); routers compute nothing. No response contains a proxy URL, a secret, or scraped content.

| Caller | `GET /health` body |
|---|---|
| No session (Compose healthcheck, `leadatlas doctor`, a load balancer) | `{"status": "ok"}` when the database ping succeeds within 2 s, else `503`. Nothing else: no version, counts, hostnames, component names or error text |
| Valid session | `{"status": "ok" | "warn" | "critical", "components": {database, worker, breakers, canary, parser, queue, blocks: level}, "queue": QueueStats, "blocks": {last: [...], count_1h, count_24h}}` as defined in 06 B6 |

06 lists `queue` and `blocks` under `GET /health`; this file keeps that, but only for authenticated callers, because queue depth and block history describe scraping activity and must not be readable by anything that can reach the port. Both shapes are one response model, `HealthOut`, whose detail fields are nullable.

The response header `X-LeadAtlas-Api: v1` identifies the service so another program on the port cannot pass a health check. `GET /health` carries the same security headers as every response and is limited to 10 requests per second per IP. The three detail endpoints (3.8) always require a session.

## 9. Application structure

### 9.1 File layout

```
api/
├── app.py            # create_app(settings, container=None) -> FastAPI; middleware, routers, handlers, lifespan
├── deps.py           # get_container, get_current_user, require_admin, require_csrf, page_request, lead_filter
├── errors.py         # ErrorCode, ErrorResponse, ApiError, handlers, error_response
├── middleware.py     # request id, security headers, host check, body limit (pure ASGI)
├── openapi.py        # operation ids, shared error responses, SSE schemas, export script entry point
├── sse.py            # event encoding, stream loop, connection limiter
├── auth/             # passwords.py (policy checks only), sessions.py, csrf.py, limiter.py (per-IP window, account lock)
├── schemas/          # common.py auth.py jobs.py leads.py exports.py settings.py health.py
└── routers/          # auth.py jobs.py leads.py exports.py settings.py users.py health.py outreach.py
tests/unit/api/       # one test module per router + test_auth_matrix.py test_errors.py test_sse.py test_openapi.py
```

Import rule: `api` imports `domain`, `bootstrap`, the `jobs` facade and (Phase 3) the `outreach` public schemas. It does not import `storage`, `maps`, `enrich`, `export` internals; it sees them as ports on the container.

### 9.2 Dependency injection

`create_app` stores the container on `app.state.container`. Dependencies read it; route functions receive ports, never a database session:

```python
def get_container(request: Request) -> Container
async def get_current_user(request, c = Depends(get_container)) -> User        # 401
def require_admin(user = Depends(get_current_user)) -> User                    # 403
async def require_csrf(request, user = Depends(get_current_user)) -> None       # 403, unsafe methods
def page_request(limit: int = Query(50, ge=1, le=200), cursor: str | None = Query(None, max_length=1024),
                 with_total: bool = False) -> PageRequest
def lead_filter(params: Annotated[LeadFilterIn, Query()]) -> LeadFilter
```

`require_csrf` is attached at router level to every router except `auth.login` and `health`. Tests call `create_app(settings, container=fake_container)`; no global state, no monkeypatching.

What the API uses from the container (names as in 05 section 7 and 06 A9):

| Port / service | Methods used |
|---|---|
| `JobService` (06) | `estimate`, `create`, `cancel`, `resume` |
| `JobRepo` | `get`, `list`, `list_cells` |
| `JobSignals` (06 CR-11) | `subscribe(job_id)` |
| `BusinessRepo` | `get`, `search` |
| `ExportRepo` | `create`, `get`, `list`, `set_failed`; `count_active` (07 CR1) |
| `TaskQueue` | `enqueue("run_export", {"export_id": …}, dedup_key="run_export:<id>")` |
| `UserRepo` | `verify_password`, `get`, `get_by_email`, `create`, `delete`, `list`, `set_password`; login counters (CR1) |
| `SessionRepo` | `create`, `get_valid`, `touch`, `revoke`, `revoke_all` |
| `AuditRepo` | `add(entry)` |
| `SettingsRepo`, `ProxyRepo` | `get(key)`, `put(key, value)` for scoring; proxy CRUD |
| `SmtpSettingsService` and other outreach services (10) | as specified in 10 |
| `health_service` (06) | summary and the three components |
| `Clock` | `now`, `sleep` |

### 9.3 Middleware order (outermost first)

1. Request id (generate 16 random bytes hex; ignore any client-supplied id).
2. Security headers.
3. CORS (outside the checks below so their error responses also carry CORS headers).
4. Host check.
5. Body size limit.
6. Routing; then dependencies (session, role, CSRF); then the handler.

An access log line per request: method, route template (not the raw path), status, duration, request id, user id. Query strings and bodies are not logged.

### 9.4 Lifespan

Startup, in order; any failure aborts startup with a clear log line and a non-zero exit:

1. Validate settings (CORS entries, `secret_key` length ≥ 32, `allowed_hosts` non-empty).
2. Build the container with `build_container(settings, role="api")` (unless one was injected). The API process never drives a browser and never calls Google (06).
3. Check the database is reachable and the schema is current (`check_schema_current`, 05). An API running on an old schema is refused, not degraded.
4. **Recovery hook**: call 06's `maintenance.recover_on_start` through the container (CR2). It resets cells of jobs left `RUNNING` and enqueues a `run_job` task for any unfinished job that has no live task. It is idempotent (`dedup_key="run_job:<job_id>"`, `has_live`), so it is safe that the worker runs the same hook. Its purpose in the API is that a job created while no worker was up is never lost. The API does not execute jobs.
5. Start the `JobSignals` listener (it reconnects by itself, 06).

Shutdown: set the SSE shutdown event, wait up to 5 s for streams to close, stop the listener, `await container.aclose()`. Expired sessions are removed by storage's sweep (05), not by the API.

`create_app` itself performs no I/O, so importing the app and generating OpenAPI need no database.

### 9.5 OpenAPI

- `operation_id` = `<router>_<function>` (for example `jobs_create`, `leads_list`), set by `generate_unique_id_function`. Renaming a route function is a contract change.
- Every route passes `responses=errors_for(401, 403, 404, …)`, a helper that maps status codes to `ErrorResponse`, so the generated client knows the error type.
- The SSE endpoint is documented with `text/event-stream`, and the payload models (`SseSnapshot`, `SseProgress`, `SseCell`, `SseBlock`, `SseDone`) are added to `components.schemas` explicitly so the frontend gets types for them.
- Enums are emitted once as named schemas (not inlined), giving stable TypeScript unions.
- **Export for the frontend**: `make openapi` runs `python -m leadatlas.api.openapi --out frontend/openapi/openapi.json`. Output is deterministic: sorted keys, 2-space indent, trailing newline. `make openapi-check` regenerates to a temp file and fails on any difference; it is part of `make check` and CI, so the committed contract can never lag the code. The frontend generates its types from that file (09).

## 10. Test plan

All tests use `httpx.AsyncClient` with `ASGITransport` against `create_app(settings, container=fakes)`: in-memory repositories from `tests/fakes/`, a fake clock, a scripted `JobService`. No network, no database, no real sleeping.

| # | Test | Method | Pass condition |
|---|---|---|---|
| A1 | Auth matrix | Parametrised over **every route in the app** (enumerated from `app.routes`) × {no session, member, admin} against the expected table in 2.6 | Status is 401 / 403 / not-401-or-403 as specified. A route missing from the table fails the test, so a new endpoint cannot ship without an auth decision |
| A2 | Login | Correct, wrong password, unknown email, 129-char password | 200 with cookie flags (`HttpOnly`, `SameSite=Lax`, `Path=/`); identical 401 bodies; 422 |
| A3 | Login rate limit | 5 failures for one account, then a correct password; 20 failures from one IP across unknown emails; advance the fake clock past the window | 429 with `Retry-After` and no password verification while locked; then 200 after the window |
| A4 | Session expiry and logout | Fake clock past idle and absolute limits; logout then reuse the cookie; delete the user | 401 in each case; cookie cleared |
| A5 | Session fixation | Login while presenting an old cookie | New id; old row gone |
| A6 | CSRF | Each unsafe route without the header, with a wrong token, with a foreign `Origin`, with `text/plain` | 403 `csrf_failed` ×3, 415; with the correct token the request passes |
| A7 | Validation errors | Bad `JobSpec` (0 keywords, radius 50, unknown field), bad filter (`min_score=200`, `in_area` without `job_id`), bad cursor, non-UUID id | 422 envelope; `details.fields[].loc` correct; the submitted values do not appear anywhere in the body |
| A8 | Error envelope everywhere | Unknown path, wrong method, oversized body, bad host, a route that raises `RuntimeError("secret detail")` | Envelope shape on all; codes 404, 405, 413, 400, 500; "secret detail" and any traceback text absent; `X-Request-ID` present |
| A9 | Domain error mapping | Fakes raising `NotFound`, `Conflict`, `LocationNotFound`, `InvalidInput`, `StorageError`, `QueueError` | Codes and statuses of section 4 |
| A10 | Jobs flow | Estimate, create, list, get, cancel, cancel again, resume from each status | Status codes of 3.3; `created_by` is the session user |
| A11 | Leads filters | One request per filter parameter and per sort | The fake repository received the expected `LeadFilter`; paging returns `next_cursor` and the second page |
| A12 | SSE stream | Fake `JobSignals` and job repo: pending → running, three progress signals, one cell, one block, completed | Events in order: `snapshot`, `progress`×4 (first carries `status: running`), `cell`, `block`, `done`; stream closes; payloads match 5.2 |
| A13 | SSE heartbeat, fallback, reconnect | 15 s of silence; listener down with a row change and no signal; reconnect with `Last-Event-ID`; malformed header | `: ping` emitted; `progress` still arrives within `sse_poll_interval_s`; reconnection starts with a fresh `snapshot`; malformed header ignored |
| A14 | SSE limits and cleanup | Open 5 streams as one user; disconnect one | Fifth gets 429; counter returns to the right value after disconnect |
| A15 | Exports | Create, poll, download as owner, as another member, as admin; not-ready, expired, file missing | 202, 200, 404, 200, 409, 410, 410; headers of 6.6; body bytes equal the file |
| A16 | Export concurrency limit | Third active export for one user | 429 |
| A17 | Secrets never returned | PUT SMTP with a password, GET; PUT proxies with credentials, GET; schema walk of 6.4 | No secret substring in any response; `password_set: true`; masked URL; schema walk passes |
| A18 | SMTP password semantics | Omitted, `null`, new value, `""` | Kept, kept, replaced, cleared |
| A19 | Proxy validation | SOCKS5 with credentials, bad scheme, keep-by-id, delete-by-omission | 422, 422, stored URL unchanged, row removed |
| A20 | Users | Create duplicate, delete self, delete last admin, delete other | 409, 409, 409, 204 and their sessions gone |
| A21 | Audit | Each action in 6.5 | Exactly one entry with actor, action, target; `details` holds no secret |
| A22 | Security headers and CORS | Any response; preflight from an allowed and a foreign origin; app factory with `cors_origins=["*"]` | Headers of 6.2; allowed origin echoed with credentials; foreign origin gets no CORS headers; `ConfigError` |
| A23 | Health | `/health` with the fake DB up and down; unauthenticated detail endpoints | 200 minimal body + `X-LeadAtlas-Api`; 503 envelope; 401 |
| A24 | OpenAPI contract | Generate the schema | Every operation has an `operationId`, a 2xx response schema (or 204), and error responses; committed `frontend/openapi/openapi.json` equals the generated one |
| A25 | Lifespan | Start with unfinished jobs in the fake; start with migrations behind | recovery hook called once; startup refused |

## 11. Acceptance criteria

1. Every endpoint of 01 section 8 exists with the method, path, auth, models and status codes of section 3 (outreach in Phase 3). A1–A25 pass.
2. mypy strict and import-linter pass; no router function exceeds 25 lines or contains a loop over domain objects.
3. `make openapi-check` is green; the frontend builds from generated types only.
4. A fresh install started with defaults listens on `127.0.0.1` only, rejects every non-health request without a session, and serves no docs.
5. Restarting the API while a job runs: the job continues (recovery hook) and an open dashboard reconnects its event stream without a page reload.
6. No response, log line or audit entry contains a password, token, or proxy credential (A17, A21, plus a log-capture assertion in A2).

## 12. Pitfalls from research

| Seen in reference projects | Our rule |
|---|---|
| No authentication at all; default bind `0.0.0.0` | Sessions required everywhere except `/health` and login; loopback bind; A1 enumerates routes so nothing ships unauthenticated |
| CORS `*` together with credentials | Exact-origin allow-list; `*` is a startup error |
| Config endpoints that returned static values and options that did nothing | No stub endpoints; `extra="forbid"`; every accepted field has an effect that a test observes |
| SMTP password stored and returned in plaintext | Encrypted at rest, write-only, `password_set` flag |
| Proxy credentials shown in UI and logs | Masked form built from parsed parts; labels cannot contain credentials |
| UI types disagreed with backend field names (`company_name` vs `name`) | Types generated from OpenAPI; `make openapi-check` in CI |
| Results only downloadable as a file; no paging; endpoint returned 400 until the job completed | Leads are queryable at any time with keyset paging, during a running job as well |
| Cancel only flipped a flag and the job later became "completed" | `cancel` returns `202` and the truth arrives through `status`/`done` events; states are the orchestrator's, never invented by the API |
| No progress reporting; clients polled every few seconds | SSE with snapshot, heartbeat and resumable ids |
| Jobs stuck in "working" after a restart | Recovery hook in the lifespan |
| Errors returned as plain text or with framework defaults | One envelope from every layer, closed set of codes |
| A local service on a fixed port could be impersonated or reached through DNS rebinding | `Host` allow-list, identifying header on `/health`, body limit |

## 13. Proposed settings

| Setting | Default | Reason |
|---|---|---|
| `bind_port` | 8000 | 01 has `bind_host` only |
| `allowed_hosts` | `localhost`, `127.0.0.1`, `[::1]` | Host header allow-list (DNS rebinding) |
| `trusted_proxies` | empty | Peers whose `X-Forwarded-For` is honoured |
| `cookie_secure` | auto: true iff all `cors_origins` are `https` | Works on local HTTP, safe once deployed with TLS |
| `session_idle_ttl_s` | 43,200 | 12 h idle logout |
| `session_absolute_ttl_s` | 1,209,600 | 14 days maximum session age |
| `login_max_failures_per_email` | 5 | Brute-force limit |
| `login_max_failures_per_ip` | 20 | Password-spraying limit |
| `login_window_s` | 900 | Window for both |
| `max_body_bytes` | 1,048,576 | JSON body cap |
| `import_max_bytes` | 10,485,760 | Suppression import cap |
| `estimate_rate_per_min` | 10 | Protects the geocoder quota |
| `export_max_active_per_user` | 2 | Bounds disk and database load |
| `sse_max_streams_per_user` | 4 | Tabs per user (`sse_poll_interval_s` and `sse_heartbeat_s` are proposed by 06) |
| `sse_max_streams_total` | 50 | Process-wide cap |
| `sse_max_lifetime_s` | 3,600 | Forces periodic re-authentication |
| `api_docs_enabled` | `false` | Interactive docs are a development aid |

## 14. Contract change requests

Requests against [01-contracts.md](01-contracts.md) / `domain/`. Nothing there has been edited.

| # | Request | Why | Until accepted |
|---|---|---|---|
| CR1 | `UserRepo.register_login_failure(user_id, *, max_failures: int, lock_s: int) -> datetime | None` (atomic increment of `failed_logins`; sets and returns `locked_until` at the limit) and `UserRepo.register_login_success(user_id) -> None` (resets the counter, sets `last_login_at`); `User` exposes `is_active` and `locked_until` | 05 has the columns but lists no method that maintains them | Per-IP limit only; per-account lock not enforced |
| CR2 | `Container.recover_on_start()` (or `JobService.recover_unfinished()`) exposed for `role="api"`, delegating to 06 `maintenance.recover_on_start` | The lifespan hook must not import jobs internals | The API skips the hook; the worker's own recovery still runs |
| CR3 | 06 B6 / 01 section 8: `GET /health` returns only `{"status"}` without a session and the full component summary with one (section 8 here) | 06 puts queue and block detail on `/health`, which 01 implies is the unauthenticated probe | Section 8 here is followed |
| CR4 | Add `ErrorCode` values to the summary in 01 section 8 (the list in section 4 here), and note the delete paths `DELETE /users/{id}`, `DELETE /suppressions/{id}` | 01 writes `DELETE /users` and `DELETE /suppressions` without an id | Section 3 here is followed |
| CR5 | Add endpoints to 01 section 8: `GET /exports` (own exports, paged; `ExportRepo.list` already exists in 05), `POST /auth/password` (change own password), `PATCH /users/{id}` (role), and for webhooks (07 section 7) `GET/POST /settings/webhooks`, `DELETE /settings/webhooks/{id}`, `POST /settings/webhooks/{id}/test` (ADMIN; secret returned once on create; URL validated per 07 7.2) | The dashboard cannot list past exports or manage webhooks; password changes need the CLI | Not implemented; CLI `user set-password` covers passwords |
| CR6 | Add settings to 01 section 7: the table in section 13, and state the default of `cors_origins` (`["http://localhost:3000"]`) | 01 lists `cors_origins` without a default | Defaults here are used |
| CR7 | Endorse the requests this file depends on: 05 CR-2 (`LeadFilter`, `LeadSort`, `PageRequest`, `Page`), 05 CR-3 (`JobRepo.list_cells`, `CellRecord`), 05 CR-5 (user, session, audit, export, settings, proxy ports), 06 CR-10 (`HealthRepo`), 06 CR-11 (`JobSignals`), 07 CR1 (`ExportRepo.count_active`, `sha256`) | The routers map directly onto them | Implement against the names in section 0 |
