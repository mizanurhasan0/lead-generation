# 09. Frontend

Folder: `frontend/`. Phase 2; the outreach screens (2.11 to 2.13 and the SMTP tab of 2.14) are Phase 3. Stack: Next.js App Router, TypeScript strict, TanStack Query, Tailwind, shadcn/ui, Leaflet with OpenStreetMap tiles. Tooling follows [11-quality.md](11-quality.md) section 5.

The frontend codes against the API summary in [01-contracts.md](01-contracts.md) section 8 and the models in sections 2 and 3, `LeadFilter` / `LeadSort` / `Page` in [05-storage.md](05-storage.md) section 8.1, the SSE events in [06-jobs-reliability.md](06-jobs-reliability.md) section A8, and the outreach rules in [10-outreach.md](10-outreach.md).

[08-api.md](08-api.md) did not exist when this file was written. Every API detail that 01 does not fix is marked **[A-n]** here, is isolated in one named adapter file, and is listed in section 9 so the owner of 08 can confirm or correct it. After 08 lands, the generated types are the truth; only the adapter files change.

## 1. Principles

1. **The OpenAPI document is the only type source.** `make openapi` writes `frontend/openapi.json`; `pnpm gen:api` runs `openapi-typescript` and writes `src/lib/api/schema.d.ts`. Both files are committed; CI regenerates and fails on a diff. No hand-written request or response types exist anywhere. Feature code imports aliases from `src/lib/api/types.ts`, which only re-exports `components["schemas"][...]`.
2. **One typed client.** `src/lib/api/client.ts` wraps `openapi-fetch` (created from the generated `paths`). No other `fetch` call to `/api` exists; an ESLint rule forbids `fetch(` outside `lib/api`.
3. **Server state lives in TanStack Query. UI state lives in the URL or in the component.** Filters, sort, view mode, wizard step, open drawer: URL query. Dialog open flags, form drafts: component state. There is no global client store.
4. **Client-side data only.** Server Components render static shells. All data is fetched in client components through the one client, so there is one data path and the session cookie stays between the browser and the API.
5. **Small single-purpose components.** A component file has at most 200 lines (ESLint `max-lines`, blank lines and comments excluded). A page file composes feature components and has at most 60 lines. Tables, filters, maps, dialogs and row renderers are separate files.
6. **No dead inputs.** Every control changes a request field or visible state, and a test proves it (section 7.1). A control whose backend support is missing is not rendered.
7. **Honest values.** `null` is shown as an em dash with the accessible label "unknown". `false` and an empty list are shown as "No" and "None". The UI never prints "N/A" and never invents a value. A failed check (`CheckOutcome.succeeded = false`, a `BLOCKED` fetch) is displayed as "could not check", never as "no".
8. **Accessible.** Everything works by keyboard; every control has a label; focus is visible and managed (dialogs trap and restore focus; route changes move focus to the page heading); colour is never the only signal (status has text and an icon); contrast meets WCAG 2.1 AA; motion respects `prefers-reduced-motion`.
9. **Responsive down to tablet.** Minimum supported width 768 px. Below 1024 px the sidebar collapses to icons and the leads filter panel becomes a sheet. Phones are not a target.
10. **Untrusted content.** Business names, descriptions, page titles and URLs come from the web. They are rendered as text only. `dangerouslySetInnerHTML` is forbidden by lint. A URL becomes a link only through `ExternalLink`, which accepts `http` and `https` schemes and sets `rel="noopener noreferrer nofollow"` and `target="_blank"`.
11. **English first, Bangla ready.** All UI text goes through the i18n layer (1.1).

### 1.1 i18n mechanism

- No library. `src/lib/i18n/messages/en.ts` exports a nested object `as const`; its type `Messages` is the key source. `bn.ts` is typed `DeepPartial<Messages>`; a missing key falls back to English.
- `useT()` returns `t(key, params?)`. `key` is a dot path checked by TypeScript (`"jobs.status.partial"`). Parameters use `{name}` placeholders. Plurals are objects `{ one, other }` selected with `Intl.PluralRules`.
- Locale: cookie `leadatlas_locale` (`en` or `bn`), read by the root layout, provided by `I18nProvider`, changed from the user menu. No locale prefix in routes. `<html lang>` follows the locale.
- Formatting helpers in `lib/i18n/format.ts` use `Intl`: `formatNumber`, `formatDateTime`, `formatDuration`, `formatDistance` ("450 m" below 1 km, else "1.2 km"). The Bangla locale tag is `bn-BD-u-nu-latn`, so digits stay Latin and copied numbers paste correctly into spreadsheets.
- Enum values are translated by key (`enum.cellStatus.blocked`). Data from Google or websites is never translated. Server `error.message` and `PlanEstimate.warnings` are shown as received.
- ESLint `react/jsx-no-literals` forbids raw text in JSX outside `components/ui`.
- Phase 2 ships `en.ts` complete and `bn.ts` with navigation, statuses and common actions, to prove the fallback path.

## 2. Information architecture

### 2.1 Route map

| Route | Screen | Role | Phase |
|---|---|---|---|
| `/login` | Login | public | 2 |
| `/` | Dashboard | any | 2 |
| `/search/new` | New Search wizard | any | 2 |
| `/jobs`, `/jobs/[jobId]` | Jobs list, Job detail | any | 2 |
| `/leads` (`?lead=<id>` opens the drawer), `/leads/[businessId]` | Leads, Lead detail | any | 2 |
| `/exports` | Exports | any | 2 |
| `/campaigns`, `/campaigns/new`, `/campaigns/[campaignId]` | Campaigns | any | 3 |
| `/templates`, `/templates/new`, `/templates/[templateId]` | Templates | any | 3 |
| `/suppressions` | Suppression list | any (delete: ADMIN) | 3 |
| `/settings/smtp`, `/settings/proxies`, `/settings/scoring`, `/settings/users` | Settings | ADMIN | 2 (SMTP: 3) |
| `/health` | Health | any | 2 |

### 2.2 App shell

- `app/(app)/layout.tsx` renders `AppShell` inside `AuthGate`. `AuthGate` loads `GET /auth/me`; while loading it shows a full-page skeleton; on 401 it redirects to `/login?next=<path>`.
- Sidebar (a `nav` landmark): Dashboard, New Search, Jobs, Leads, Exports, Campaigns, Templates, Suppression, Health, Settings. Settings is hidden for `MEMBER`; visiting an admin route as `MEMBER` shows `ErrorState` "not allowed". Phase 3 entries are absent until Phase 3.
- Top bar: page title (`h1`), health dot (from `GET /health`, links to `/health`), locale switch, user menu (email, role, Log out).
- A "Skip to content" link is the first focusable element. Toasts use an `aria-live="polite"` region.

Every screen below lists: **Data**, **Layout**, **Components**, **States**, **Actions**. Unless a screen says otherwise, the states are: *loading* = skeleton of the final layout (no spinner-only pages); *error* = `ErrorState` with the error code and a Retry button; *empty* = `EmptyState` with one primary action.

### 2.3 Login (`/login`)

- **Data:** none on load. `POST /auth/login` on submit.
- **Layout:** centred card: product name, email, password, submit.
- **Components:** `LoginForm`.
- **States:** submitting (button busy, fields disabled); invalid credentials (inline message from `error.code`, focus returns to the password field); network error (inline, retry).
- **Actions:** submit. On success invalidate `['auth','me']` and go to `next` if it is a same-origin path that starts with a single `/`, else `/`. An already signed-in user is redirected away from `/login`.

### 2.4 Dashboard (`/`)

- **Data:** `GET /stats/summary` [A-2]; `GET /jobs?status=running&status=pending` [A-6] refetched every 5 s while the list is non-empty; `GET /jobs?limit=8`; `GET /health` every 30 s.
- **Layout:** health strip on top; KPI row; two columns: running jobs, recent jobs.
- **Components:** `HealthStrip`, `KpiTile` ×6 (businesses, with email, with phone, average score, leads added in 7 days, jobs in 7 days), `RunningJobCard` (name, `StageStepper` compact, `ProgressCounters` compact, Cancel), `RecentJobsTable` (name, `StatusBadge`, places, finished).
- **States:** each block loads and fails independently. No running job: a one-line hint with a "New search" button. A `partial` recent job shows its stop reason in the badge tooltip and text.
- **Actions:** New search; open a job; cancel a running job (`ConfirmDialog`); open Health.
- The dashboard opens **no** SSE stream; it polls one list request. Browsers allow about six connections per origin and streams are reserved for Job detail.

### 2.5 New Search wizard (`/search/new?step=what|where|options|review`)

- **Data:** `GET /scoring/profiles` [A-4]; `POST /geocode` [A-3] on demand; `POST /jobs/estimate` in Review; `POST /jobs` on submit; `GET /jobs/{id}` when opened with `?from=<jobId>` (duplicate a job).
- **Layout:** `WizardStepper` (four steps, clickable back, forward only when the current step is valid) above one step panel; Back / Next at the bottom. Where and Review use two columns (form, map).
- **Form state:** one `react-hook-form` instance for a draft that maps one to one to `JobSpec`, validated with a zod schema typed `satisfies z.ZodType<JobSpec>`. The draft is mirrored to `sessionStorage` (`leadatlas.wizard.v1`) and cleared on submit.

| Step | Controls | `JobSpec` field | Rules |
|---|---|---|---|
| What | `KeywordChips` | `keywords` | 1..20 chips, each 2..120 characters after trim. Enter or comma adds; paste splits on comma and newline; duplicates (case-insensitive) are ignored with a hint; Backspace in the empty input selects the last chip; each chip has a "Remove <keyword>" button |
| What | Job name | `name` | Suggested as "<first keyword> in <place>" until the user edits it |
| Where | `LocationPicker` mode: City | `location = {kind: "city", name, country_code}` | Name 2..120. Country select (ISO alpha-2, "Any country" = null). A "Find" button calls `POST /geocode` and draws the returned boundary. No request while typing: the Nominatim policy forbids autocomplete |
| Where | Mode: Radius | `{kind: "radius", center, radius_m}` | Click or drag sets the centre; latitude and longitude number fields; radius field in km (0.1 to 200) plus slider; a draggable edge handle |
| Where | Mode: Area | `{kind: "bbox", bbox}` | Draw a rectangle; four number fields; corner handles; shows width × height in km; `min < max` enforced; crossing the antimeridian is rejected with a message |
| Options | Collect mode radio cards | `collect_mode` | Fast, Detailed, Hybrid (default), each with a one-line trade-off |
| Options | Enrich mode radio cards | `enrich_mode` | Off, Homepage, Key pages (default), Deep |
| Options | Verify emails, Detect tech | `verify_emails`, `detect_tech` | When enrich mode is Off both are unchecked, disabled, sent as `false`, and a hint says why |
| Options | Max results, Max duration | `max_results`, `max_duration_s` | Results: empty = no limit, else ≥ 1. Duration entered in minutes |
| Options | Score profile select | `score_profile` | Options from [A-4] |
| Options | Advanced (collapsed): language, cell size, max depth, saturation threshold, strict clip, max cells | `language`, `grid.*` | Ranges come from the generated schema; empty cell size = automatic |
| Review | Summary with an Edit link per step; `EstimateCard`; map with the area | — | See below |

- The country select exists only in City mode, because `JobSpec` has no country for the other modes (request C-1). In Radius and Area modes a "Go to place" box uses `POST /geocode` only to move the map.
- **Estimate.** Entering Review, and any later change of the draft, calls `POST /jobs/estimate` once (keyed by a hash of the spec; no call per keystroke). `EstimateCard` shows cells, searches, the time range ("about 4 to 9 min") and the warnings. If `est_duration_s_high > max_duration_s` it adds "this search may stop at the time limit and end partial".
- **States:** estimate loading (card skeleton, submit disabled); estimate error `location_not_found` (message in the card with a link back to Where); validation errors from the API mapped to fields and the wizard jumps to the first failing step; submit pending.
- **Actions:** Start search requires a successful estimate for the current draft. `POST /jobs`, then go to `/jobs/{id}`. Enter never submits the wizard from a text field; it adds a chip or moves to the next field.

### 2.6 Jobs list (`/jobs?status=`)

- **Data:** `GET /jobs` with `status` filter [A-6], keyset pages of 25; refetched every 5 s only while a visible row is `pending` or `running`.
- **Layout:** status filter chips; `DataTable`: name, keywords (first two, "+n"), location summary, `StatusBadge` with stop reason, stage, places found / new, created, duration; row actions menu.
- **States:** empty (no jobs: "Start your first search"); empty for a filter ("No jobs with this status", Clear filter).
- **Actions:** open; cancel (pending or running); resume (partial, failed, cancelled); duplicate (opens the wizard with `?from=`); view leads.

### 2.7 Job detail (`/jobs/[jobId]?keyword=`)

- **Data:** `GET /jobs/{id}`; `GET /jobs/{id}/cells` [A-5]; SSE `GET /jobs/{id}/events` through `useJobEvents` (4.4).
- **Layout:** header (name, `StatusBadge`, actions); `StopReasonBanner`; `StageStepper`; `ProgressCounters`; two columns: cell map, and spec summary plus block notices.
- **Components:**
  - `StageStepper`: QUEUED, PLANNING, COLLECTING, DETAILING, ENRICHING, SCORING, DONE. DETAILING is marked "skipped" unless `collect_mode` is hybrid; ENRICHING is "skipped" when `enrich_mode` is off. The current step has `aria-current="step"`.
  - `ProgressCounters`: cells done / total with a bar, cells blocked, places found, places new, details done / total, websites done / total, elapsed time and time limit. Updated in an `aria-live="off"` region; a visually hidden polite region announces only stage changes and the final status.
  - `StopReasonBanner` (status `partial` or `cancelled`): one text per `StopReason` with the next step. `blocked`: "Google refused further searches. Results so far are saved. Wait before resuming." `max_duration`, `error_budget`, `max_results`: what was hit and that Resume continues with the unfinished cells. `format_changed`: "Google changed its data format. Resuming will not help." with a link to Health. Status `failed` shows `job.error` in an error banner.
  - `BlockNotice`: latest `block` event (target, kind, "waiting N s").
  - `MapView` + `CellLayer`: one rectangle per cell of the selected keyword (keyword select above the map), styled by `CellStatus`, with a legend and a tooltip (status, found, new, depth). Statuses differ by fill pattern and border style as well as colour: pending (grey outline), running (blue, pulsing unless reduced motion), done (green fill), split (dashed outline, children drawn on top), blocked (red hatch), failed (dark red cross-hatch), skipped (light grey).
- **States:** loading; not found (`ErrorState` with a link to Jobs); live (an indicator "Live" or "Updating every few seconds" when the hook fell back to polling); terminal.
- **Actions:** Cancel (`ConfirmDialog`; pending or running; the button shows "Cancelling…" until the status changes); Resume (partial, failed, cancelled; a 409 is shown as a toast with the server message); View leads (`/leads?job=<id>`); Export (opens `ExportDialog` with `job_id` set); Duplicate.

### 2.8 Leads (`/leads`)

- **Data:** table view: `GET /leads` or, with `?job=`, `GET /jobs/{id}/leads`, as an infinite query over keyset cursors, first page with `with_total=true`. Map view: `GET /leads/points` [A-7]. Drawer: `GET /leads/{id}`.
- **Layout:** toolbar (search box, active filter chips, table/map toggle, column chooser, Export, and in Phase 3 "Create campaign"); `FilterPanel` on the left (a sheet below 1024 px); table or map on the right; `LeadDrawer` over the right edge.
- **URL is the saved filter.** Every filter, the sort and the view are query parameters, so a filtered view can be bookmarked and shared. `features/leads/filter-params.ts` is the only place that parses and serialises them (zod; unknown or invalid parameters are dropped, never thrown). Cursors are not in the URL.

| URL parameter | Control | `LeadFilter` field |
|---|---|---|
| `job` | Job scope chip (set by links from a job) | `job_id` |
| `q` | Search box (debounced 400 ms, min 2 characters) | `q` |
| `country`, `city`, `category` | Country select, text fields | same names |
| `email` = `yes` / `no`, `verified` = `yes` | "Has email" tri-state, "Verified email" checkbox | `has_email`, `has_verified_email` |
| `phone` = `yes` / `no`, `line` (repeatable) | "Has phone" tri-state, line type checkboxes | `has_phone`, `phone_line_type` |
| `site` = `yes` / `no`, `kind` (repeatable) | "Has website" tri-state ("No website" shortcut = `site=no`), website kind checkboxes | `has_website`, `website_kind` |
| `social` = `yes` / `no` | "Has social profile" | `has_social` |
| `rating`, `reviews`, `score` | Minimum rating (0 to 5, step 0.5), minimum reviews, minimum score slider | `min_rating`, `min_reviews`, `min_score` |
| `profile` | Score profile select | `score_profile` |
| `pixels` = `yes` / `no`, `pixel` (repeatable), `cms` (repeatable) | "Runs ad pixels", pixel and CMS checkboxes | `has_pixels`, `pixels`, `cms` |
| `in_area` = `yes` / `no` | "Inside the search area" (rendered only with `job`) | `in_area` |
| `seen` | "Seen since" date | `seen_after` |
| `sort`, `dir` | Column header click | `sort` (`LeadSort`), `descending` |
| `view` = `table` / `map`, `lead` | Toggle, drawer | — |

- **Table** (`LeadsTable` on `DataTable`): columns name, category, city, phone (with line-type label), email (first `EMAIL` contact, see [A-8]), website (domain plus kind badge), rating, reviews, score, socials (icons with names), pixels, CMS, distance (only with `job`), last seen. Sortable headers are exactly the `LeadSort` values; `distance` only with `job`. `ColumnChooser` stores visible columns in `localStorage` (`leadatlas.leads.columns.v1`); name is always visible.
- **Paging:** Next / Previous over pages already held by the infinite query; page size 25, 50 or 100; "1 to 50 of 1 240" when `total` is known, "of at least N" when `total_is_lower_bound`. Changing a filter resets to page one.
- **Selection:** row checkboxes and a header checkbox for the page. After selecting a page, a bar offers "Select all N leads matching this filter". Selection is either a set of ids (at most 1 000, the `business_ids` limit) or the flag "all matching".
- **Map** (`LeadsMap`): `MapView` + `LeadMarkerLayer` with clustering (section 5); marker popup with name, category, score and `DistanceBadge` (with `job`), and "Open details". When the response is truncated a banner says "Showing the first N leads. Narrow the filter to see all."
- **States:** loading (table skeleton with the real columns); empty for a filter ("No leads match", Clear filters); empty database ("No leads yet", New search); partial page error (rows stay, an inline bar offers Retry).
- **Actions:** filter, sort, choose columns, open the drawer, select, Export (`ExportDialog` with the selected ids or the current filter), copy email or phone (`CopyButton`), Create campaign (Phase 3, section 2.11).

### 2.9 Lead detail

**Decision:** a drawer on `/leads` (`?lead=<id>`) is the normal way in, so the list keeps its place. The same `LeadDetail` component is also the page `/leads/[businessId]` for direct links and "open in new tab". The drawer is a modal dialog: focus moves in, Escape closes, focus returns to the row.

- **Data:** `GET /leads/{id}`; with `?job=` the list's item (which carries `distance_m` and `in_area`) seeds the cache.
- **Layout and components** (stacked sections):
  1. `LeadHeader`: name, primary category, rating and reviews, `ScoreBadge`, links "Open in Google Maps" and website.
  2. `LeadFacts`: address parts, phone raw and normalised (E.164, national, line type, valid), all categories, price level, status text, plus code, opening hours table, attributes, first and last seen.
  3. `ContactList`: three groups (emails, phones, social profiles). Each row: value with `CopyButton`, "Official" badge when `is_official`, confidence as a percentage with a meter, flags as labelled chips (`MX_OK` "mail domain verified", `MX_FAIL` "mail domain has no mail server", `ROLE`, `FREE_MAIL`, `DISPOSABLE`, `OWN_DOMAIN`, …), and a collapsible list of source pages.
  4. `ScoreBreakdown`: total, profile label, and one row per `ScorePart` (name, signed points, reason), sorted by absolute points. The rows sum to the total.
  5. `WebsitePanel`: domain, final URL, `FetchStatusBadge`, pages crawled, title, description, email host, crawl time, error text. `mismatch = true` shows a warning: "The website does not seem to belong to this listing. Contacts were not collected."
  6. `TechPanel`: CMS, pixels, mobile friendly, HTTPS; each tri-state (yes, no, unknown).
  7. `MiniMap`: one marker; with `job`, also the `DistanceBadge`.
- **States:** loading skeleton per section; not found; no website (`website_kind = none`: sections 5 and 6 are replaced by "This business has no website"); website not crawled yet (`website = null` with a site: "Not enriched yet").
- **Actions:** copy values; open external links; Previous / Next lead within the current page (drawer only).

### 2.10 Exports (`/exports`)

- **Data:** `GET /exports` [A-9]; `GET /exports/{id}` every 2 s for each row that is `pending` or `running`; `POST /exports`.
- **Layout:** `DataTable`: created, by, format, profile, filter summary (chips built by `filter-params.ts`), rows, size, `StatusBadge`, action.
- **Components:** `ExportDialog` (format CSV / XLSX / JSON, profile compact / full, a scope line "12 selected leads" or "all 1 240 leads matching the current filter"), `ExportsTable`.
- **States:** empty ("No exports yet", link to Leads); `failed` rows show the error; `expired` rows show "File removed" instead of Download.
- **Actions:** Download is a plain link to `GET /exports/{id}/download` with the `download` attribute (same origin, cookie auth). After `POST /exports` a toast says "Export started" with a link to this page, and a second toast with a Download link appears when it is ready.
- Webhook delivery (07 section 7) has no UI in Phase 2. No placeholder control is rendered.

### 2.11 Campaigns (Phase 3)

Rules and states are defined in [10-outreach.md](10-outreach.md); the UI shows them and never re-implements them.

- **List `/campaigns`.** Data: `GET /campaigns`. Table: name, `StatusBadge`, "Test" badge, sent / total, created, scheduled. Action: New campaign.
- **Builder `/campaigns/new`** (and a `draft` opened at `/campaigns/[id]`). Data: `GET /templates`, `POST /campaigns` or `PUT /campaigns/{id}`. One form:
  - name; template select with a read-only preview;
  - audience: either the lead filter carried in the URL (same parameters as 2.8, shown as chips with "Edit in Leads") or "N selected leads". Selected ids are handed over from Leads through the query cache key `['handoff','campaign-audience']`; after a reload the builder says "The selection is gone. Go back to Leads.";
  - audience policy: Strict (default). The wider options are visible to `ADMIN` only and need a confirmation dialog that states what is widened;
  - test mode (on by default for a new campaign) and test limit;
  - legal basis note.
- **Draft detail.** Data: `POST /campaigns/{id}/preview`, `GET /campaigns/{id}/preflight`.
  - `RecipientPreviewCard`: eligible, suppressed, already contacted, each ineligible reason, duplicate addresses, "mail domain not verified" as information, and a sample of 20.
  - `PreflightChecklist`: one row per rule with pass or fail and a link to where it is fixed (SMTP settings, template, …).
  - Start: `ConfirmDialog` with the recipient count, the sender, test or live, an optional schedule time, and a required checkbox "I have checked that I may contact these recipients under the laws that apply to them". Sends `POST /campaigns/{id}/start`. A 409 `campaign_not_startable` refreshes the checklist and lists `details.failures`.
- **Running or finished detail.** Data: `GET /campaigns/{id}` every 5 s while `scheduled` or `sending`; `GET /campaigns/{id}/recipients`.
  - `ProgressCounters` per recipient status; effective caps and "next send at"; `PauseReasonBanner` with a text per reason code; a notice "Bounces reported later by email are not detected automatically"; recipients `DataTable` with a status filter (address, business link, status, reason, attempts, sent time, server reply); tab with the template snapshot.
  - Actions: Pause, Resume, Cancel (`ConfirmDialog`), Duplicate (new draft; for a test campaign also "Duplicate as live").
- **States:** preview loading can take seconds: the card shows a busy state and the Start button stays disabled. Empty audience: the card explains which counts are zero.

### 2.12 Templates (Phase 3)

- **Data:** `GET /templates`, `GET /templates/{id}`, `POST /templates`, `PUT /templates/{id}`, `DELETE /templates/{id}`, `POST /templates/preview` (debounced 500 ms after the last edit).
- **Layout:** list page with a table (name, format, updated, issues badge). Editor page in two columns: form (name, subject, format switch, body text areas in a monospace font, `VariableChips` that insert `{{ name }}` at the cursor) and `TemplatePreview` (rendered subject, HTML and text tabs, sample lead picker: built-in sample or a lead found by name).
- **Security:** the HTML preview is shown in `<iframe sandbox="" srcdoc=…>` (no scripts, no same-origin access). It is never injected into the page.
- **States:** `TemplateIssueList` shows each issue with field and line; clicking one focuses that position. A template with issues can be saved; a banner says it cannot be used to start a campaign. Delete refused with `template_in_use`: toast with the server message.
- **Actions:** save, delete (`ConfirmDialog`), duplicate.

### 2.13 Suppression list (Phase 3)

- **Data:** `GET /suppressions` (search `q`, kind, reason; keyset pages), `POST /suppressions`, `DELETE /suppressions`, `POST /suppressions/import`, `GET /suppressions/export`.
- **Layout:** toolbar (search, kind and reason filters, Add, Import, Export) and a `DataTable`: value, kind, reason, source, note, added.
- **Components:** `AddSuppressionDialog` (address or domain, note), `ImportSuppressionDialog` (file field accepting `.csv`, `.txt`, `.xlsx` up to 10 MB; result panel with added, already present, invalid, domains added, truncated).
- **States:** empty ("Nobody is suppressed yet"); import running (dialog busy, cannot close); import error by code (`file_too_large`, `unsupported_file_type`).
- **Actions:** add (optimistic, 4.3); delete (ADMIN; the row menu is disabled for reasons `unsubscribe` and `complaint` with the tooltip "Opt-outs cannot be removed"); import; export (plain download link).

### 2.14 Settings (ADMIN)

`app/(app)/settings/layout.tsx` renders tabs. Each tab is one form with Save; an unsaved-changes guard warns before leaving.

- **SMTP (`/settings/smtp`, Phase 3).** Data: `GET/PUT /settings/smtp`, `POST /settings/smtp/test`. Sections: connection (host, port, encryption, username, password), sender (from name, from email, reply-to, organisation, postal address), limits (per hour, per day, minimum interval, warm-up switch with the ramp shown), test recipient. The password field is write-only: placeholder "Saved. Leave empty to keep it" when `password_set`; an empty field sends `null`. `VerifiedBadge` shows verified or "Not verified since the last change"; "Send test message" calls the test endpoint and shows the result text. Turning warm-up off needs a `ConfirmDialog`.
- **Proxies (`/settings/proxies`).** Data: `GET/PUT /settings/proxies`. A list editor: one row per proxy (label, URL). Stored credentials are shown masked exactly as the API returns them; a masked row sent back unchanged keeps its secret [A-10]. Server validation errors (for example SOCKS5 with credentials) appear on the row.
- **Scoring (`/settings/scoring`).** Data: `GET/PUT /settings/scoring` (`ScoreProfile` list, 03 section B3). Left: profile list (built-in ones read-only with "Duplicate"). Right: `ScoreProfileEditor`: name (pattern `^[a-z][a-z0-9_]{1,31}$`), label, description, one integer field per signal. Live validation mirrors `validate_profile`: positive weights 0..100, penalties −100..0, positive weights sum to exactly 100 (a running total is shown and Save is disabled until it is 100). Server validation stays authoritative and its errors map to fields.
- **Users (`/settings/users`).** Data: `GET/POST/DELETE /users`. Table (email, role, created). Add user dialog (email, role, initial password with confirmation). Delete with `ConfirmDialog`; the current user's own row has no delete action.

### 2.15 Health (`/health`)

- **Data:** `GET /health`, `GET /health/breakers`, `GET /health/canary`, `GET /health/parser`, `GET /health/blocks` [A-11]; all refetched every 30 s while the tab is visible.
- **Layout:** four cards.
  - `BreakerTable`: target, `BreakerState` badge, last failure cause, "retry in N s" countdown for open breakers.
  - `CanaryCard`: last runs (time, mode, result, fields missing).
  - `ParserDriftCard`: per field, how often a fallback path won; a warning row when a field is above the threshold reported by the API.
  - `BlockEventsTable`: last 50 block signals (time, target, kind, detail, job link).
- **States:** each card loads and fails alone. "No block signals recorded" is a success state, not an empty-error.
- **Actions:** none that change state. Links to affected jobs.

## 3. Component inventory

Shared components live in `components/shared/` and `components/map/`. Feature components named in section 2 live in their feature folder.

| Component | Props (summary) | Used by |
|---|---|---|
| `DataTable<T>` | `columns`, `rows`, `getRowId`, `sort?`, `onSortChange?`, `selection?`, `onSelectionChange?`, `visibleColumns?`, `isLoading`, `emptyState`, `caption` | Jobs, Leads, Exports, Campaigns, Suppression, Health, Users |
| `Pager` | `hasPrevious`, `hasNext`, `onPrevious`, `onNext`, `pageSize`, `onPageSizeChange`, `rangeLabel` | every paged table |
| `ColumnChooser` | `columns`, `visible`, `onChange`, `storageKey` | Leads |
| `FilterPanel` | `value: LeadFilterParams`, `onChange`, `jobScoped`, `profiles` | Leads |
| `FilterChips` | `value`, `onRemove`, `readOnly?` | Leads, Exports, Campaign builder |
| `StatusBadge` | `kind: "job" \| "cell" \| "export" \| "campaign" \| "recipient" \| "breaker" \| "fetch"`, `value`, `detail?` | all lists and details |
| `StageStepper` | `stage`, `skipped: JobStage[]`, `compact?` | Dashboard, Job detail |
| `ProgressCounters` | `items: {label, value, total?, tone?}[]`, `compact?` | Dashboard, Job detail, Campaign detail |
| `MapView` | `center`, `zoom`, `bounds?`, `children` (layers), `ariaLabel`, `onReady?` | Wizard, Job detail, Leads, Lead detail |
| `CellLayer` | `cells: JobCellView[]`, `onCellFocus?` | Job detail |
| `LeadMarkerLayer` | `points: LeadPoint[]`, `onOpen(id)`, `showDistance` | Leads map |
| `AreaLayer` | `bbox?`, `circle?`, `tone` | Wizard review, Job detail |
| `LocationPicker` | `value: LocationSpec \| null`, `onChange`, `errors` | Wizard |
| `KeywordChips` | `value: string[]`, `onChange`, `max`, `error?` | Wizard |
| `EstimateCard` | `estimate?`, `isLoading`, `error?`, `maxDurationS` | Wizard |
| `ScoreBadge` / `ScoreBreakdown` | `score: LeadScore \| null` | Leads, Lead detail |
| `ContactList` | `contacts: Contact[]`, `phone: PhoneNumber \| null` | Lead detail |
| `DistanceBadge` | `meters: number \| null` | Leads map, Lead detail |
| `ExternalLink` | `href`, `children` (renders plain text when the URL is not http or https) | everywhere a web URL is shown |
| `CopyButton` | `value`, `label` (announces "Copied") | Lead detail, Leads |
| `ConfirmDialog` | `title`, `body`, `confirmLabel`, `tone`, `onConfirm` (async; shows busy and error), `requireCheckbox?` | cancel, delete, start |
| `EmptyState` | `title`, `hint?`, `action?` | every list |
| `ErrorState` | `error: ApiError`, `onRetry?` | every query boundary |
| `Unknown` | none (the em dash with its label) | every nullable value |
| `FormField` | `label`, `hint?`, `error?`, `children` (wires `id`, `aria-describedby`, `aria-invalid`) | every form |
| `WizardStepper` | `steps`, `current`, `onSelect`, `isStepValid` | Wizard |

`components/ui/` holds the shadcn/ui primitives (button, input, select, dialog, sheet, tabs, table, tooltip, toast, …) as generated; only design tokens are changed there.

## 4. Data layer

### 4.1 Client, errors, auth

- **Same origin.** The browser only talks to its own origin. `next.config.ts` `rewrites()` forwards `/api/:path*` to `LEADATLAS_API_ORIGIN` (default `http://127.0.0.1:8000`), and `compress` is `false` so event streams are not buffered. The app runs with `next start`, so the setting is read at process start, not at build time. No `NEXT_PUBLIC_*` variable is used; values the browser needs (tile URL, default locale, map start) are read by the root layout at request time (`dynamic = "force-dynamic"`) and passed to `RuntimeConfigProvider`. One build therefore runs in every environment.
- **`ApiError`** (`lib/api/errors.ts`): `{status, code, message, details}` parsed from the envelope `{"error": {...}}`. A response without the envelope (a proxy error page, a network failure) becomes code `network_error` or `bad_response`. The client throws `ApiError` for every non-2xx.
- **Handling by status:**

| Status | Behaviour |
|---|---|
| 401 | Clear the query cache and go to `/login?next=…`. Not applied to `/auth/login` and to the first `/auth/me` |
| 403 | `ErrorState` "not allowed" in a query; toast in a mutation |
| 404 | `ErrorState` "not found" with a link to the parent list |
| 409 | Toast with `message`; the affected queries are invalidated because local state was stale |
| 422 | Forms: `details` [A-12] is mapped to fields with `setError`; unmapped items appear in a form-level summary that receives focus |
| 429 | Toast "Too many requests"; queries retry after `Retry-After` |
| 5xx, network | Queries: up to 2 retries with backoff, then `ErrorState` with Retry. Mutations: never retried automatically |

- **Messages.** `t("errors." + code)` when the key exists, otherwise the server `message`. The code is always shown in small print for support.
- **CSRF** [A-1]. `lib/api/csrf.ts` reads the token and the client sends it as `X-CSRF-Token` on every non-GET request. This file is the only place that knows where the token comes from.
- **Session.** Cookie based, set by the API. The frontend never reads or stores credentials. Log out calls `POST /auth/logout`, clears the query cache and `sessionStorage`, and goes to `/login`.

### 4.2 Query keys

Keys are built only by factories in `features/<area>/keys.ts`. Shape: `[area, kind, ...params]`.

| Area | Keys |
|---|---|
| auth | `['auth','me']` |
| stats | `['stats','summary']` |
| jobs | `['jobs','list',{status}]`, `['jobs','detail',id]`, `['jobs','cells',id]`, `['jobs','estimate',specHash]` |
| leads | `['leads','list',{filter,limit}]` (infinite), `['leads','points',{filter}]`, `['leads','detail',id]` |
| exports | `['exports','list']`, `['exports','detail',id]` |
| campaigns | `['campaigns','list']`, `['campaigns','detail',id]`, `['campaigns','recipients',id,{status}]`, `['campaigns','preview',id]`, `['campaigns','preflight',id]` |
| templates | `['templates','list']`, `['templates','detail',id]`, `['templates','preview',hash]` |
| suppressions | `['suppressions','list',{q,kind,reason}]` |
| settings | `['settings','smtp']`, `['settings','proxies']`, `['settings','scoring']`, `['scoring','profiles']`, `['users','list']` |
| health | `['health','summary']`, `['health','breakers']`, `['health','canary']`, `['health','parser']`, `['health','blocks']` |

Defaults: `staleTime` 30 s (detail of a running job: 0, it is fed by events), `gcTime` 5 min, `refetchOnWindowFocus` true, `refetchIntervalInBackground` false, no retry on 4xx.

**Polling is the exception and is listed here in full:** running jobs on the Dashboard and Jobs list (5 s, only while such rows exist), unfinished exports (2 s), a `scheduled` or `sending` campaign (5 s), health (30 s), and the Job detail fallback (4.4). Everything else is fetched on demand or pushed.

### 4.3 Mutations

| Mutation | On success | Optimistic |
|---|---|---|
| Login, logout | Invalidate or clear everything | no |
| Create job | Seed `['jobs','detail',id]`; invalidate `['jobs','list']`, `['stats']` | no |
| Cancel job | Invalidate job detail and lists (events also arrive) | Only the local flag "Cancelling…"; the status is never guessed |
| Resume job | Invalidate job detail, cells, lists | no |
| Create export | Invalidate `['exports','list']` | no |
| Save, delete template | Invalidate templates list and detail | Delete: row removed, restored on error |
| Save campaign draft | Invalidate campaign detail, preview, preflight, list | no |
| Start, pause, resume, cancel campaign | Invalidate campaign detail, recipients, list | no: these have real-world effects and wait for the server |
| Add suppression | Invalidate suppressions; invalidate every `['campaigns','preview']` | Row inserted at the top, rolled back on error |
| Delete suppression | Invalidate suppressions | Row removed, restored on error |
| Import suppressions | Invalidate suppressions and campaign previews | no |
| Save SMTP, proxies, scoring; send test | Invalidate that settings key; scoring also `['scoring','profiles']`; SMTP also every `['campaigns','preflight']` | no |
| Add, delete user | Invalidate `['users','list']` | no |

Optimistic updates are used only where the action is reversible, has no outside effect, and the server answer is predictable. Each one implements `onMutate` (snapshot), `onError` (restore and toast), `onSettled` (invalidate).

### 4.4 Job events (`features/jobs/hooks/use-job-events.ts`)

Event names and payloads are those of 06 section A8: `snapshot {job}`, `progress {status, progress}`, `cell {cell_id, keyword, status, found, new, depth, saturated_unsplit}`, `block {...}`, `done {status, stop_reason, error}`. The stream `id` is a timestamp and every new connection starts with a `snapshot`.

1. **Connect** when the job is not terminal and the tab is visible: `new EventSource("/api/v1/jobs/<id>/events")` (same origin, the cookie is sent). At most one stream exists per tab.
2. **Merge into the cache** with `queryClient.setQueryData`, never component state:
   - `snapshot`: replace `['jobs','detail',id]`.
   - `progress`: set `status` and `progress` on the cached job. Ignore it if its `progress.updated_at` is older than the cached one.
   - `cell`: update the matching `(keyword, cell_id)` in `['jobs','cells',id]`. If the cell is unknown, or the status is `split` (children exist that the event does not describe), schedule one refetch of the cells query, at most once every 2 s.
   - `block`: keep the latest in hook state for `BlockNotice`.
   - `done`: set status, stop reason and error; close the stream; invalidate job detail, cells, `['jobs','list']`, `['leads','list']` and `['stats']`.
3. **Reconnect.** A dropped connection is retried by the browser itself, which sends `Last-Event-ID`; the server answers with a fresh `snapshot`, so nothing is lost. If the browser gives up (`readyState` is `CLOSED`), the hook fetches `GET /jobs/{id}` once to classify (401 goes to login, 404 stops, terminal stops) and otherwise reconnects after 1, 2, 5, 10, then 30 s, invalidating the cells query on each new connection.
4. **Fallback to polling.** After three failed connections in a row, or when `EventSource` is missing, the hook polls `GET /jobs/{id}` every 3 s and the cells every 10 s until the job is terminal, tries the stream again every 60 s, and reports `mode: "polling"` so the page can say so.
5. **Visibility.** When the tab has been hidden for 30 s the stream is closed; when it becomes visible the hook reconnects (and gets a snapshot).
6. **Cleanup.** The stream is closed on unmount and on job id change.

The hook returns `{mode: "live" | "polling" | "idle", lastBlock}`. Components read the job and the cells from their queries.

## 5. Map details

| Topic | Decision |
|---|---|
| Library | `leaflet` only, used directly through our own thin React wrapper. `react-leaflet` is not used: its licence is outside the permitted list in 11-quality section 3 |
| Loading | Every map component is imported with `next/dynamic(..., { ssr: false })` from one file, `components/map/index.ts`. Leaflet touches `window` on import, so nothing under `components/map/` may be imported any other way (lint rule). Leaflet's CSS is imported once in that folder. While loading, a fixed-size placeholder prevents layout shift |
| `MapView` | Creates the map in an effect, exposes it through `MapContext`, destroys it on unmount, and calls `invalidateSize` when its container resizes (drawer, sheet, tab) |
| Layers | A layer component reads `MapContext`, adds a layer group in an effect, updates it when props change, removes it on unmount. Layers render `null` into React |
| Tiles | URL template and attribution come from runtime config: `LEADATLAS_TILE_URL` (default `https://tile.openstreetmap.org/{z}/{x}/{y}.png`), `LEADATLAS_TILE_ATTRIBUTION` (default "© OpenStreetMap contributors" linking to the copyright page). `maxZoom` 19. The attribution control is always visible. No tile prefetching and no bulk download, as the OSM tile policy requires; heavier use means pointing the setting at another provider |
| Markers | `L.circleMarker` on the canvas renderer (`preferCanvas: true`). No image marker icons, which avoids the bundler asset-path problem and keeps thousands of markers cheap |
| Clustering | `supercluster` builds an index from the points (pure code, unit-tested without a DOM). On `moveend` and `zoomend` (debounced 100 ms) the layer asks for clusters in the current bounds and zoom and redraws. A cluster shows its count; clicking or pressing Enter on it zooms to the cluster's expansion zoom. Designed for 5 000 points |
| Point data | `GET /leads/points` [A-7] returns compact points (id, name, category, lat, lng, score, distance) for the current filter with a server cap and a `truncated` flag. The map never loads full `LeadView` objects |
| Drawing | Our own small tools in `components/map/draw/`, no drawing library. Radius: click sets the centre; a centre marker and one edge handle are draggable. Area: "Draw area" arms a mode in which pointer down, move, up draws a rectangle (map dragging is off while armed; Escape cancels); four corner handles adjust it. The number fields are always present and are the accessible way to set the same values; map and fields update each other |
| Geometry | Pure helpers in `lib/geo.ts` (unit-tested): radius to bounds, bbox width and height in km, clamp to valid ranges, antimeridian check |
| Keyboard | The map container is focusable with an `aria-label`; arrow keys pan and `+` / `−` zoom (Leaflet defaults). Every piece of information on a map is also available without it: cells as counters, leads as the table, locations as fields |
| Performance guards | One keyword's cells at a time on Job detail (a job can have up to `max_cells` cells per keyword); cell rectangles on canvas; cluster redraw debounced; map view of leads capped by the server; the map is not mounted while the table view is active; `fitBounds` runs once per data set, not on every update |
| Start view | Last used centre and zoom from `localStorage` (`leadatlas.map.view.v1`), else `LEADATLAS_MAP_START` (default `23.8,90.4,6`) |

## 6. Folder structure and conventions

```
frontend/
├── package.json  pnpm-lock.yaml  .nvmrc  next.config.ts  tsconfig.json
├── eslint.config.mjs  .prettierrc  vitest.config.ts  playwright.config.ts  components.json
├── openapi.json                      written by `make openapi`, committed
├── src/
│   ├── app/
│   │   ├── layout.tsx  providers.tsx  globals.css  error.tsx  not-found.tsx
│   │   ├── login/page.tsx
│   │   └── (app)/
│   │       ├── layout.tsx            AuthGate + AppShell
│   │       ├── page.tsx              Dashboard
│   │       ├── search/new/page.tsx
│   │       ├── jobs/page.tsx  jobs/[jobId]/page.tsx
│   │       ├── leads/page.tsx  leads/[businessId]/page.tsx
│   │       ├── exports/page.tsx
│   │       ├── campaigns/…  templates/…  suppressions/page.tsx
│   │       ├── settings/layout.tsx  settings/{smtp,proxies,scoring,users}/page.tsx
│   │       └── health/page.tsx
│   ├── features/<area>/              auth, dashboard, search, jobs, leads, exports,
│   │   ├── components/               campaigns, templates, suppressions, settings, health
│   │   ├── hooks/
│   │   ├── api.ts                    query and mutation option factories for this area
│   │   ├── keys.ts
│   │   └── index.ts                  the area's public surface
│   ├── components/
│   │   ├── ui/                       shadcn/ui primitives
│   │   ├── shared/                   section 3
│   │   └── map/                      MapView, layers, draw/, index.ts (dynamic exports)
│   ├── lib/
│   │   ├── api/                      schema.d.ts (generated), types.ts, client.ts, errors.ts, csrf.ts
│   │   ├── i18n/                     index.ts, format.ts, messages/en.ts, messages/bn.ts
│   │   ├── config/                   runtime config provider
│   │   ├── geo.ts  url.ts  utils.ts
│   └── test/                         setup.ts, render.tsx (all providers), msw handlers
└── e2e/
    ├── fixtures/api/                 JSON per endpoint and scenario; tiles/blank.png
    ├── support/mock-api.ts           route registration and the unmatched-request guard
    └── *.spec.ts
```

| Topic | Convention |
|---|---|
| Files | kebab-case (`lead-drawer.tsx`, `use-job-events.ts`); one component per file; tests beside the file as `*.test.ts(x)` |
| Names | Components PascalCase; hooks `useX`; named exports only (Next.js `page` and `layout` defaults excepted) |
| Imports | `@/` alias for `src/`. `lib` imports nothing from `components` or `features`. `components` never import `features`. A feature imports another feature only through its `index.ts`. Enforced by `no-restricted-imports` patterns |
| Pages | Read route and search parameters, render feature components. No data logic |
| Forms | `react-hook-form` + zod. Each schema is declared `satisfies z.ZodType<GeneratedType>`, so a contract change breaks the build instead of drifting |
| Styling | Tailwind utilities and shadcn tokens; no inline hex colours; status colours come from one map in `status-badge.tsx` |
| TypeScript | `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`; no `any`, no non-null `!` without a comment |
| ESLint | Next core-web-vitals, `@typescript-eslint` strict type-checked, `jsx-a11y` recommended, `react-hooks`, `react/jsx-no-literals`, `react/no-danger`, `max-lines` 200 for `.tsx`, the `fetch` and map import restrictions |
| Prettier | Defaults plus the Tailwind plugin |
| Scripts | `dev`, `build`, `start`, `lint`, `typecheck`, `test`, `e2e`, `gen:api`, `check:api` (regenerate and fail on a diff). `make check` runs lint, typecheck, test and `check:api` when `frontend/` exists |
| Dependencies | Each one is recorded in `docs/DEPENDENCIES.md` with its licence. Expected: next, react, @tanstack/react-query, openapi-fetch, openapi-typescript, tailwindcss, the Radix packages pulled in by shadcn/ui, lucide-react, react-hook-form, zod, leaflet, supercluster; development: vitest, @testing-library/react, msw, @playwright/test, @axe-core/playwright, vitest-axe, ajv |

## 7. Testing

### 7.1 Unit and component tests (Vitest, Testing Library, jsdom)

| Target | What is asserted |
|---|---|
| `filter-params.ts` | Round trip for generated filters (parse of serialise equals the input); invalid parameters are dropped; every `LeadFilter` field in the generated type is either mapped or on an explicit "not exposed" list (a new backend field fails the test until someone decides) |
| Wizard draft to `JobSpec` | Changing each control changes exactly its field; enrich Off forces both flags to false; the result passes the generated schema. This is the "no dead inputs" test |
| `KeywordChips` | Enter, comma, paste, duplicates, limits, keyboard removal |
| `use-job-events` | With a fake `EventSource`: snapshot, progress ordering, cell merge, split triggers one refetch, `done` closes and invalidates, reconnect schedule with fake timers, fallback to polling after three failures, close when hidden |
| `lib/api/errors.ts` and client | Envelope parsing, non-envelope bodies, 401 redirect rule, CSRF header on non-GET only |
| Forms | 422 details land on the right fields; the summary receives focus |
| `DataTable`, `Pager`, `ColumnChooser` | Sorting callbacks, selection (page and all-matching), persistence, `aria-sort` |
| `ScoreBreakdown`, `ContactList`, `Unknown` | Null, false and empty render differently; parts sum to the total |
| `ExternalLink` | `javascript:` and `data:` URLs render as text |
| i18n | Missing Bangla key falls back; plural selection; number format keeps Latin digits |
| `lib/geo.ts`, cluster index | Radius to bounds, antimeridian rejection, cluster counts and expansion zoom |
| Score profile editor | Sum rule and ranges match the server rule on shared example profiles |
| Fixtures | Every file in `e2e/fixtures/api/` validates against `openapi.json` with `ajv`, so fixtures cannot drift from the contract |

Data hooks are tested against `msw` handlers. Map components are covered by the pure helpers here and by the end-to-end tests.

### 7.2 End-to-end tests (Playwright)

`e2e/support/mock-api.ts` registers `page.route("**/api/**")` handlers that answer from fixtures. A final catch-all handler **fails the test** on any unmatched `/api/**` request, and tile requests are answered with a local blank PNG, so the suite needs no backend and no internet. Event streams are fulfilled with a recorded `text/event-stream` body. The suite runs against `next build` + `next start`.

| # | Scenario | Proves |
|---|---|---|
| 1 | Open `/leads` signed out, log in, land on `/leads` | Auth gate, `next` handling |
| 2 | A 401 in the middle of a session | Cache cleared, redirect to login |
| 3 | Wizard by keyboard only: chips, City mode with Find, options, review, start | Keyboard path, estimate shown before submit, `POST /jobs` body equals the expected `JobSpec` |
| 4 | Wizard Radius and Area modes with map drawing and with number fields | Both input paths give the same `LocationSpec` |
| 5 | Estimate returns `location_not_found`; submit returns 422 on a field | Errors appear at the right step and field |
| 6 | Job detail with a recorded stream: stages advance, counters change, cells recolour, `done` arrives | Live merge into the page without a reload |
| 7 | Stream ends `partial` with `blocked` | Stop reason banner, Resume offered, status never shown as completed |
| 8 | Stream endpoint fails three times | Page says it is polling and still reaches the final state |
| 9 | Cancel a running job | Confirm dialog, "Cancelling…" until the status event, no optimistic status |
| 10 | Leads: apply filters, sort, change page, reload the URL | Requests carry the right query; the state survives a reload |
| 11 | Leads: column chooser and page size persist | Local preferences |
| 12 | Leads map view with 3 000 fixture points | Clusters render; zooming splits them; a marker opens the drawer; truncated banner |
| 13 | Lead drawer and lead page for: full lead, no website, website mismatch, failed fetch | Every section; unknown versus no |
| 14 | Select 3 leads and export; select all matching and export; download when ready | `POST /exports` body (ids versus filter), polling stops, download link |
| 15 | Empty database | Every list shows its empty state with the right action |
| 16 | API returns 500 on a list | Error state with code and a working Retry |
| 17 | Member opens `/settings/users` | Not-allowed state; no Settings entry in the navigation |
| 18 | Scoring editor: weights not summing to 100, then valid | Save disabled, then `PUT` body correct |
| 19 | Health page with an open breaker and a failed canary | Countdown, warning rows |
| 20 | Switch to Bangla | Navigation and statuses change; untranslated strings stay English; no layout break |
| 21 | Tablet viewport 768 px on Leads and Job detail | Sidebar icons, filter sheet, no horizontal page scroll |
| 22 (Phase 3) | Campaign: draft, preview counts, preflight failure, fix, start with the checkbox | Checklist and 409 handling; start body |
| 23 (Phase 3) | Campaign detail while sending: pause, resume, cancel | Actions, counters, pause reason banner |
| 24 (Phase 3) | Template editor: typo variable, missing unsubscribe, valid preview | Issues with lines; preview inside a sandboxed frame |
| 25 (Phase 3) | Suppression: add, import a file, protected row cannot be deleted | Optimistic add, result counts, disabled delete |

### 7.3 Accessibility checks

- `@axe-core/playwright` runs on every screen in scenarios 3, 6, 10, 13, 14, 18, 19 and the Phase 3 screens; the test fails on any `serious` or `critical` violation.
- `vitest-axe` runs on every shared component in its main states.
- Manual checklist per screen in the hand-back report: tab order, visible focus, dialog focus trap and return, 200% zoom, reduced motion.

## 8. Acceptance criteria and pitfalls

### 8.1 Acceptance criteria

- [ ] `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build` and `pnpm e2e` pass; `pnpm check:api` reports no diff.
- [ ] No hand-written API type exists; `grep` finds request and response shapes only in `schema.d.ts`.
- [ ] A search can be started from the browser, with cells, searches, time range and warnings shown before submit (scenario 3).
- [ ] Job progress is live through one event stream, survives a dropped stream, and falls back to polling (scenarios 6, 8).
- [ ] A partial job shows its stop reason and is never presented as completed (scenario 7).
- [ ] Leads are paged by the server; no screen loads an unbounded list; filters, sort and view live in the URL (scenario 10).
- [ ] Table and map show the same filter; the map handles 3 000 points smoothly (scenario 12).
- [ ] Export works from a selection and from a filter and has a visible button and history (scenario 14).
- [ ] Every screen has loading, empty and error states (scenarios 15, 16).
- [ ] Unknown, no and empty are visually and textually different everywhere (scenario 13).
- [ ] No component file exceeds 200 lines; no page file exceeds 60.
- [ ] Every wizard and filter control changes a request field (unit tests in 7.1).
- [ ] Axe reports no serious or critical violation; the wizard is fully usable by keyboard (scenario 3).
- [ ] Works at 768 px width (scenario 21).
- [ ] All text comes from the message files; Bangla can be switched on and falls back per key (scenario 20).
- [ ] The e2e suite makes no request that leaves the test process.
- [ ] Phase 3: a campaign cannot be started from the UI without the acknowledgement checkbox, and server precondition failures are shown as a checklist (scenario 22).

### 8.2 Pitfalls to design against

| Pitfall seen in research | Our guard |
|---|---|
| One 800-line table component doing fetching, filtering, expansion and dialogs | 200-line limit by lint; pages compose; `DataTable` knows nothing about leads |
| UI types disagreeing with the backend (`company_name` versus `name`) | Generated types only; zod schemas tied to them with `satisfies`; fixtures validated against the OpenAPI file |
| `setInterval` polling everywhere (3 s and 10 s loops) | One event stream for job progress; the complete polling list in 4.2; polling stops when nothing is running or the tab is hidden |
| Inputs that do nothing (`max_results`, config pages) | Principle 6 with the wizard mapping test; unsupported controls are not rendered |
| No pagination of results; client-side text filter over everything | Keyset paging and server-side filters only |
| Export exists in the client code but has no button | Export in the Leads toolbar, on Job detail, and an Exports page; scenario 14 |
| No progress and no per-item error state | Stage stepper, counters, cell map, block notices, fetch status per website |
| Cancel that only flips a flag in the UI | Status changes only when the server says so; "Cancelling…" in between |
| API URL inlined at build time | Same-origin rewrite configured at process start; no `NEXT_PUBLIC_*` |
| Distance computed only when the map is viewed | Distance comes from the API (`distance_m`) and appears in table, map and export alike |
| Map shown as a modal over a re-parsed file | Map is a view of the same server query as the table |
| "N/A" strings and missing-versus-failed confusion | Principle 7 and the `Unknown` component |
| Enter submitting half-filled forms | Enter never submits the wizard; chips consume it |
| Free-text locations that fail late | City is resolved with Find and shown on the map before submit; the estimate must succeed before Start |

## 9. Contract change requests

Nothing in `01-contracts.md` or any other spec file was edited.

### 9.1 Change to 01-contracts (`domain/`)

| # | Request | Reason | Until accepted |
|---|---|---|---|
| C-1 | `JobSpec.country_code: str \| None = None`, used as the phone default region and as `CellQuery.country_code` when the location is a radius or a bbox (a city location keeps its own `country_code`) | PLAN decision 2 asks for a country per search; today only `CityLocation` can carry one | The country select is rendered in City mode only |

### 9.2 Assumptions about 08-api, to confirm or correct

| # | Assumption | Isolated in |
|---|---|---|
| A-1 | Session cookie is HttpOnly and SameSite=Lax. CSRF is double-submit: a readable cookie `leadatlas_csrf`, echoed in the header `X-CSRF-Token` on every non-GET request. `GET /auth/me` returns `{id, email, role}`; unauthenticated requests get 401 with code `unauthenticated` | `lib/api/csrf.ts`, `features/auth` |
| A-5 | `GET /jobs/{id}/cells` returns a list of `JobCellView {keyword, cell: Cell, status: CellStatus, found, new}` for all keywords | `features/jobs/api.ts` |
| A-6 | `GET /jobs` accepts a repeatable `status` query parameter and `limit`, `cursor` | `features/jobs/api.ts` |
| A-8 | `WebsiteProfile.contacts` is ordered: by kind, then `is_official` first, then confidence descending. The table shows the first email; the frontend does not re-rank | `features/leads` |
| A-10 | `GET /settings/proxies` returns proxies with masked credentials; a masked value sent back unchanged in `PUT` keeps the stored secret | `features/settings` |
| A-12 | Validation errors use status 422, code `validation_error`, and `details = {"fields": [{"path": [..], "message": str}]}` with `path` matching the request body | `lib/api/errors.ts` |
| A-13 | `GET /leads` and `GET /jobs/{id}/leads` take the `LeadFilter` fields as query parameters with the names in 05 section 8.1 (sets as repeated parameters), plus `limit`, `cursor`, `with_total`, and return `Page[LeadView]` | `features/leads/filter-params.ts` |
| A-14 | `POST /exports` body is `{filter: LeadFilter, format, profile}` and returns an `ExportFile` view `{id, status, format, profile, filter, row_count, size_bytes, error, created_at, finished_at, expires_at, created_by}` with `status` in `pending, running, ready, failed, expired` (05 `export_file`) | `features/exports` |
| A-15 | The event stream is served with `Content-Type: text/event-stream`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no` | `use-job-events.ts` |
| A-16 | Error codes the UI treats specially: `unauthenticated`, `forbidden`, `not_found`, `conflict`, `validation_error`, `location_not_found`, `rate_limited`, plus the outreach codes of 10 section 13.4 | `lib/i18n/messages` |
| A-17 | Every operation has a stable `operationId`, and enums are emitted as named schemas | generated types |

### 9.3 New endpoints requested (not in 01 section 8)

| # | Endpoint | Shape | Reason | Until accepted |
|---|---|---|---|---|
| A-2 | `GET /stats/summary` | `{businesses, with_email, with_phone, avg_score, leads_7d, jobs_7d, jobs_running}` (integers; `avg_score` nullable) | Dashboard KPIs without loading lists | The KPI row is not rendered |
| A-3 | `POST /geocode` | Body `{name, country_code}`; returns `GeoArea`; 404 `location_not_found`. Uses the `Geocoder` port and its rate limit | Show the resolved city boundary before submit; move the map in the other modes | No Find and no "Go to place" control; the city is first checked by the estimate |
| A-4 | `GET /scoring/profiles` | `[{name, label, description}]`, any signed-in user | The wizard and the leads filter need profile names; `/settings/scoring` is admin only | Members see only `default` |
| A-7 | `GET /leads/points` | `LeadFilter` query; returns `{points: [{id, name, category, lat, lng, score, distance_m}], truncated: bool}`, capped by a server setting (suggested `map_max_points = 5000`) | Map view without loading full leads | The map pages through `GET /leads` with `limit=200` up to 2 000 leads and shows the truncated banner |
| A-9 | `GET /exports` | Keyset page of the `ExportFile` view, newest first | Export history | The page lists only exports started in this browser session |
| A-11 | `GET /health/blocks` | `limit` (default 50); list of `{observed_at, target, kind, detail, job_id}` from the block events that 06 already records | "Last block signals" on Health | The card is not rendered |
| — | Outreach endpoints | See [10-outreach.md](10-outreach.md) section 13.4 | Screens 2.11 to 2.13 | Phase 3 |

### 9.4 Settings proposed (frontend process environment, read at start or per request)

| Setting | Default | Reason |
|---|---|---|
| `LEADATLAS_API_ORIGIN` | `http://127.0.0.1:8000` | Target of the same-origin `/api` rewrite |
| `LEADATLAS_TILE_URL` | `https://tile.openstreetmap.org/{z}/{x}/{y}.png` | Tile provider can change without a rebuild |
| `LEADATLAS_TILE_ATTRIBUTION` | `© OpenStreetMap contributors` | Must match the tile provider |
| `LEADATLAS_MAP_START` | `23.8,90.4,6` | First map view before any is remembered |
| `LEADATLAS_DEFAULT_LOCALE` | `en` | Locale when no cookie is set |

Requests to other owners: `make openapi` (11-quality) should write `frontend/openapi.json`; `docker-compose.yml` should run the frontend with `next start` and pass the settings above.
