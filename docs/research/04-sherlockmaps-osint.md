# Research notes: SherlockMaps + OSINT tools (company-level ideas)

> Read-only review of reference projects. Ideas and facts only, written in our own words. No code was copied.

# Technical review: SherlockMaps + five OSINT tools

Everything below was read from source or docs unless marked "inferred". Nothing was run or built. I found no text in the repos addressed to an agent.

## PART A — SherlockMaps (`.../repos/Ayyouboss0011_SherlockMaps`)

### 1. Architecture
- **Two containers.** `crawler` is FastAPI plus Playwright/Chromium under Xvfb (internal port 8000, host 6970, 2 GB limit). `leadgenui` is Next.js 14 (internal 3000, host 3008).
- **UI-to-API path.** The browser calls the API directly via `NEXT_PUBLIC_CRAWLER_API_URL` (inlined at build time), or through a catch-all Next route `/api/[...path]` that proxies to `CRAWLER_API_URL`.
- **One API process holds everything.** A global in-memory `QueueManager` keeps dicts of crawl and email jobs plus FIFO lists; an `EmailSenderStore` holds SMTP settings, templates, history and blacklist.
- **Background work.** Each POST spawns an asyncio task. The Maps crawl (sync Playwright) goes to the default executor, which is a thread pool; `ProcessPoolExecutor` is imported but never used, although the docs say "process-based". Email enrichment (async Playwright) runs inside the API event loop. SMTP sends use a 4-thread pool.
- **Persistence is JSON files only:**
  - `jobs_data/jobs.json` holds all jobs with full results and reviews, rewritten whole (temp file plus rename) on every state change.
  - `smtp_data/mailer.json` holds SMTP settings (password in plaintext) and templates.
  - `send_history.json` and `blacklist.json` sit beside it.
- **Weaknesses of this store:**
  - Write cost grows with total data.
  - There is no company entity or stable lead ID; companies exist only inside a job's result array, and reviews are addressed by array index.
  - There is no cross-job dedup.
  - On restart, pending/running jobs are marked cancelled rather than resumed, and restored email jobs lose their website list.

### 2. Maps crawl pipeline
- **Search.** URL is `google.com/maps/search/<prompt, spaces to plus>` with `hl=de` hardcoded. It waits for domcontentloaded plus a fixed 3 s, and retries on timeout (`max_retries` 3, `page_timeout` 30000 ms).
- **Consent.** Google's dialog is handled by clicking a button containing the German text "Alle akzeptieren" only. Third-party banners are handled by a bundled unpacked extension, "I still don't care about cookies" (GPL-3.0, so do not bundle it), loaded via `--load-extension` / `--disable-extensions-except`. Extensions need headed mode, hence Xvfb.
- **Scroll.** Wait for the `role="feed"` element (25 s). Set scrollTop to scrollHeight, wait 1.5 s, compare heights. Stop after 5 consecutive unchanged heights or 45 s. Then collect anchors whose href starts with the `/maps/place/` prefix and dedupe hrefs in order.
- **Detail pages.** The same tab navigates to each place URL in sequence (25 s timeout), waits for the name heading (15 s), and pauses 0.3–0.7 s between places.
- **Fields extracted:**
  - name, rating (first number, comma to dot), category, address, phone;
  - website (href of the "authority" link);
  - Plus Code (item id `oloc`);
  - opening hours (German aria-label, clicks the expander);
  - attributes (only two German-labelled ones: wheelchair access and on-site services);
  - reviews: opens the Reviews tab, scrolls up to 120 s or 6 stalls, max 50, capturing author name, avatar, local-guide flag, author review count, rating, text, relative time, review id, likes and photo URLs.
  - Missing values are the string "N/A". `reviews_count` is never filled.
- **Dedup key.** (lowercased name, lowercased website), within one job only.
- **URL validation.** A regex requires http(s), then dotted domain labels plus TLD, or localhost, or IPv4, with optional port and path. Companies failing it are dropped entirely, so businesses without a website are lost and the `no_website` email status is never reached.
- **Limits and config that do nothing.** `max_results` is accepted, stored and shown, but never passed to the crawler. `scroll_timeout` (45) and `max_scroll_attempts` (5) exist in config, but the extractor uses hardcoded values. The config fields also include `selector_timeout` 15000 and `request_timeout` 25000.
- **Profile.** It always uses a persistent context. API jobs get a fresh temp profile that is deleted afterwards. `use_persistent_profile=true` reuses `CHROME_PROFILE_PATH` (cookies and logins survive), one crawl at a time because Chromium locks the profile. Flags: AutomationControlled disabled, no-sandbox, 1920×1080, locale `de-DE`.

### 3. Email enrichment
- **Browser.** Separate headless Chromium with a plain context, no profile.
- **Per site.** Load the homepage (15 s timeout, 2 s settle), regex the rendered HTML, and collect same-domain or subdomain links. URLs are normalised by stripping query, fragment and trailing slash and lowercasing.
- **Page-following policy.** Links whose URL contains a keyword are visited first: kontakt, contact, impressum, about, ueber/uber-uns, team, support, help, faq, erreichbar, email, write, message. Then all other internal links. Cap is 20 pages per domain, with 1.5 s delay per page and between sites. Inferred from the loop: only links found on the homepage are actually followed.
- **Dedup.** Lowercased address, first occurrence wins, per site and across the job.
- **Source metadata.** email, source_url, company_name, job_id, domain, found_at (`additional_urls_crawled` is always 0).
- **Merge back.** Results are matched to companies by name or domain into `emails[]`. `email_status` moves not_started → pending → completed/failed for the whole job at once.
- **Trigger.** Automatic after a crawl when `auto_email_crawl` is set, or manual via `POST /email-crawl`.
- **Gaps:**
  - no mailto or obfuscation decoding;
  - no false-positive filter (asset names like `x@2x.png`, tracker addresses);
  - no robots.txt check, no MX check, no role/generic classification;
  - `max_total_pages` (200) and `timeout_per_website` (300) are declared but unused;
  - a full Chromium is used where plain HTTP would mostly do.

### 4. REST API
There is no authentication, CORS is `*` with credentials, and the default bind is `0.0.0.0`. Job states are pending → running → completed | failed | cancelled.

| Area | Endpoints | Notes |
|---|---|---|
| System | `GET /health`, `GET /status`, `GET /stats` | status gives idle/busy, active_jobs, queue_length; stats gives totals per state, companies, emails |
| Crawl | `POST /crawl` (202) | fields: prompt, output_format, headless, locale, max_results, track_reviews, auto_email_crawl, use_persistent_profile; returns job_id, status, created_at |
| | `GET /crawl/history?limit&offset` | rows include results_count, email_job_status, emails_found |
| | `GET /crawl/{id}`, `GET /crawl/{id}/results` | results returns 400 unless completed |
| | `DELETE /crawl/{id}` | cancel |
| Results | `GET /results?format=json\|csv\|pretty`, `POST /results/export`, `DELETE /results/clear` | all jobs concatenated |
| Reviews (undocumented) | `GET /reviews`, `/reviews/job/{id}`, `/reviews/company/{id}/{index}` | |
| Config | `GET/PUT /config`, `GET /browser/info`, `POST /browser/restart` | all stubs returning static values |
| Email crawl | `POST /email-crawl {job_id}`, `GET /email-crawl/{id}`, `GET /email-crawl/parent/{parent}`, `GET/DELETE /emails` | |
| Campaigns | `GET/PUT /smtp/settings`, `POST /smtp/test {to_email}` | |
| | `GET/POST /templates`, `PUT/DELETE /templates/{id}` | |
| | `GET /emails/recipients/{job_id}` | |
| | `POST /emails/send` | job_id, template_id, delay_seconds 0–60 (default 2), test; returns history_id, total_recipients, skipped_blacklisted |
| | `GET/DELETE /emails/send/history`, `POST /emails/send/{history_id}/cancel` | |
| Blacklist | `GET/POST/DELETE /email-blacklist`, `POST /email-blacklist/check`, `DELETE /email-blacklist/{email}` | |
| | `POST /email-blacklist/import-file` | multipart, .xlsx/.csv, 10 MB max |

Export formats are JSON, CSV and pretty JSON over HTTP; the CLI adds file and print.

### 5. Dashboard (LeadGenUI)
- **Stack.** Next.js 14 app router, all client components. Tailwind plus shadcn-style primitives on Base UI, lucide icons. No data-fetching library: `useState`/`useEffect` with one typed fetch wrapper (`lib/api.ts`, `lib/types.ts`). Polling is `setInterval`: 10 s for status, 3 s while any job, email crawl or send is active. UI preferences live in localStorage.
- **Three routes** under a sticky header with nav, an Online/Offline dot and a crawl-count badge.
- **`/` Dashboard:**
  - Seven KPI tiles: Crawler online, Status ready/running, Pending, Companies, Emails Found, Crawls, Errors.
  - Crawl form: search term, toggles for reviews, auto email crawl, persistent profile and headless, plus max results.
  - Combined jobs table: job id, status badge, term, results, emails, created, actions (cancel, start email crawl). Rows expand to a company sub-table: company, address, phone, website, email, email status, category, rating, with a client-side text filter.
  - Per-job "Email Results" panel with counts, an email dialog, and copy-one / copy-all.
  - There is no export button in the UI; the client method exists but is unused.
- **`/send-email`:**
  - Composer: pick a completed job and a template, set delay, toggle test mode, see template preview and recipient table with blacklisted rows flagged.
  - Blacklist manager: paste addresses with a note, import a file, remove one, clear all.
  - Send history: per-recipient status, Stop Sending, clear.
- **`/settings`:** SMTP form with a "Test Connection" box, and template CRUD in a dialog with placeholder chips and an HTML toggle.
- **Components:** `Dashboard/DashboardStats`, `Crawl/CrawlForm`, `Combined/CombinedTable` (about 800 lines, monolithic), `Email/{EmailSender,BlacklistManager,SendHistory}`, `Settings/{SmtpSettingsForm,TemplateManager}`, `Shared/{HeaderNav,StatusBadge,CollapsibleCard}`.

### 6. Email campaigns
- **SMTP fields.** host, port (587), username, password (masked on read, `password_set` flag), encryption none/starttls/ssl, from_name, from_email, enabled, test_recipient_email.
- **Template.** name, subject, body, html flag. Variables: `{{company_name}}`, `{{company_website}}`, `{{company_address}}`, `{{sender_name}}`, `{{sender_email}}`, substituted by plain string replace with no HTML escaping.
- **Sending.** Recipients are every unique email in the job. One history row per recipient is created up front as pending. A single asyncio loop sends in sequence, opening a new SMTP connection per message, then sleeps `delay_seconds`; the sleep is interruptible by a cancel event.
- **Statuses.** pending, sent, failed, skipped, cancelled. Test mode sends every message to the test recipient.
- **Blacklist enforcement.** Exact lowercase address match, snapshotted when the send starts. Blocked recipients are marked skipped. If all are blocked the API returns 400.
- **Blacklist import.** Regex-scans every cell of every sheet (openpyxl) or every CSV field, trying utf-8-sig, utf-8, then latin-1. Returns added/skipped counts.
- **Missing for compliance:**
  - no unsubscribe link, no List-Unsubscribe header, no automatic opt-out capture;
  - no domain-level suppression;
  - no sender postal address or legal footer;
  - no bounce or complaint handling;
  - no daily or hourly caps, no warm-up;
  - no per-recipient "already contacted" guard across campaigns;
  - no consent or legal-basis record;
  - no plain-text alternative for HTML mail;
  - history is trimmed to 500 rows, so the audit trail is lost;
  - blacklist additions made mid-send are ignored.

### 7. Tests and CI
- **Tests.** One pytest file with five unit tests on `CrawlerConfig`: extension discovery, browser flags, profile-path precedence via monkeypatched env.
- **CI.** None; `.github` holds only issue and PR templates. `make check` runs pytest, `compileall`, and `next build`.
- **Worth copying.** `scripts/capture_screenshots.py` drives the built UI with Playwright and fulfils every `/api/**` request from fixtures. That is a good pattern for deterministic UI end-to-end tests.
- **For our own strategy** (the repo's CONTRIBUTING lists most of these as wanted): extractor tests against saved HTML fixtures, API tests with a fake queue, and pure-function tests for dedup, URL and email parsing.

### 8. Weaknesses to do better
- **Queue.** Each background task pops "the next job" rather than its own, and nothing enforces one-at-a-time, so several submissions crawl concurrently in threads.
- **Cancel.** It only flips a flag; the browser keeps running and completion then overwrites the status with completed.
- **Dead inputs.** `max_results`, the scroll config and the `/config` endpoints do nothing.
- **Locale.** German-only selectors and consent text with hardcoded `hl=de`. Obfuscated class-name selectors have no fallback or health check.
- **CSV export.** Headers come from the first row only, so it fails when later rows carry extra keys (the merge step adds an `email` key); nested lists are written as Python repr. Empty results return 200 text/plain.
- **Security.** No auth, wildcard CORS, plaintext SMTP password, `--no-sandbox`, and unescaped template values going into HTML.
- **Privacy.** It stores reviewer names and avatars, which is personal data with no lead-gen value.
- **Data quality.** Phones are not normalised, "N/A" is used as a sentinel string, and the UI types disagree with the backend (`company_name` vs `name`).
- **Scale.** No pagination of company results, no progress reporting, no per-company error state, and a single process.

## PART B — OSINT tools, company-level ideas only

**PhoneInfoga (docs only).** The "local" scanner needs no key and no network. It parses the number and returns raw local, formatted local, E.164, international and country. The formatting doc also describes national and RFC3966 (`tel:`) forms, and input must include a country code. Carrier and line type appear in the documented output of the Numverify scanner (needs `NUMVERIFY_API_KEY` from apilayer, free monthly quota), not in the local scanner's sample. Other scanners:
- Googlesearch: no key; it only generates dork links for manual opening (social, disposable-number sites, reputation, individuals, documents).
- Googlecse: needs `GOOGLECSE_CX` and `GOOGLE_API_KEY`; 100 free queries a day, then $5 per 1,000, `GOOGLECSE_MAX_RESULTS` 10–100.
- OVH: no key; says whether a number is in an OVH VoIP range and gives the city.
- Documented limits: stable but unmaintained; does not claim verified data; no owner identification, tracking or precise location; unconfigured scanners are skipped.

**socialscan (source read).**
- Method: instead of fetching profile pages (wrong for reserved words and deleted or banned accounts), it calls each platform's sign-up validation endpoint, first obtaining any CSRF token or cookie. It never submits a sign-up.
- Result model: platform, query, message, link, and three booleans. available = success+valid+available; taken = success+valid, not available; invalid = success, not valid; failure = success false.
- Token caching: platforms needing a pre-request fetch the token once per run and reuse it, halving requests.
- Rate limits: HTTP 429 or an unexpected content type becomes a failure result with a "too many requests" message; no backoff; optional round-robin proxy list; 15 s connect timeout; fully concurrent.
- Tests hit live platforms with known taken, free and invalid names.

**maigret (source and docs read).**
- Declarative JSON site database of about 11,700 entries. Per site: `url` template with `{username}`, optional `urlProbe` (an API endpoint to fetch while `url` stays the human link), `checkType`, `presenseStrs` / `absenceStrs`, `regexCheck` for a valid handle, `headers`, `requestMethod` / `requestPayload`, `engine` (shared rules for forum software), `tags` (country, engine, topic), `protection`, `disabled`, `errors`.
- Check types: `message` (most reliable: a presence string is found and no absence string), `status_code` (2xx), `response_url` (2xx without redirect).
- Statuses: Claimed, Available, Unknown, Illegal.
- False-positive control: a global list of bot-wall signatures (Cloudflare titles and similar) maps to Unknown rather than Claimed; per-site error strings; LinkedIn's 999 is treated as not found; protection tags; retries.
- Self-check: every site stores `usernameClaimed` and `usernameUnclaimed`. `--self-check` probes both and reports mismatches, `--auto-disable` switches failing sites off, `--diagnose` explains. `--submit` auto-derives rules from a URL.
- Reports: HTML, PDF, TXT, CSV, JSON (simple/ndjson), Markdown, XMind, HTML graph, Neo4j Cypher.

**holehe (README only).** It takes an email and reports whether an account exists on 120+ consumer sites. By the README's module table it mostly probes registration endpoints, with some login and password-recovery flows, and it sometimes returns partially masked recovery email or phone. This is person-level by design: it maps an individual's private account footprint. Risks: about 30 modules are flagged as frequently rate-limited ("change your IP"), probing auth flows breaches site terms, and it is GPL. Keep it out of the pipeline.

**GHunt (README only).** An "offensive Google framework" needing an authenticated Google session (cookies via a companion extension or pasted). It looks up a person's Google account from an email or Gaia ID, plus Drive files and BSSID geolocation. Purely person-level. Risks: it runs on your own Google cookies (account suspension, session exposure), it is AGPL, and the README restricts use to personal, investigative, pentest or open-source purposes. Exclude it.

### 9. Company-level ideas worth adopting
1. **Phone validation offline.** Use the `phonenumbers` library: parse with the default region taken from the Maps country, check possible/valid, get number type (fixed, mobile, VoIP, toll-free), region and carrier where available, and store E.164 plus national display. No external API. Dedupe leads on E.164.
2. **Email and domain reality check.** Syntax check, then DNS MX lookup (fall back to A) with `dnspython`, cached per domain. Flag disposable and free-mail domains from a static list, flag role addresses (info@, kontakt@), and flag when the email domain differs from the website domain. Skip SMTP RCPT probing; it is unreliable and risks IP reputation. Never use account-existence probing.
3. **Social profile discovery.** Primary source is the company's own site: during the enrichment fetch, harvest outbound links to LinkedIn company pages, Facebook, Instagram, X, YouTube, XING. Normalise to a canonical handle.
4. **Handle verification by a small rule table.** Following maigret's concept, keep a table for 6–8 business platforms with: URL template, optional probe URL, check type, presence/absence strings, handle regex, a known-existing and a known-missing handle, and an enabled flag. Results are found / not_found / unknown, and bot-wall signatures always map to unknown.
5. **Self-check job.** Probe the known-good and known-missing handle per rule on a schedule and auto-disable any rule that fails, so selector rot is visible. Apply the same idea to our Maps selectors with a canary query.
6. **Result model.** Use socialscan's separation of "check succeeded" from "value valid" from "exists" for every verifier, so rate-limit failures never read as negatives. Add per-host token caching, low concurrency, backoff on 429, and no proxy rotation.
7. **Deliberately excluded.** Email-to-account lookup, Google-account lookup, owner identification from phone numbers, and reviewer data.

**Key files:** `core/api/server.py`, `core/api/queue_manager.py`, `core/api/email_sender.py`, `core/api/excel_import.py`, `core/extractors/maps_extractor.py`, `core/extractors/email_extractor.py`, `core/browser/browser_manager.py`, `core/models/crawler_config.py`, `LeadGenUI/src/lib/api.ts`, `LeadGenUI/src/components/Combined/CombinedTable.tsx`, `scripts/capture_screenshots.py` (all under the SherlockMaps repo); `soxoj_maigret/maigret/resources/data.json` and `docs/source/development.rst`; `iojw_socialscan/socialscan/platforms.py`; `sundowndev_PhoneInfoga/docs/getting-started/scanners.md`.
