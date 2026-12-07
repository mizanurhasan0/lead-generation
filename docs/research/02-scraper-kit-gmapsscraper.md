# Research notes: google-maps-scraper-kit (docs only) + GMapsScraper

> Read-only review of reference projects. Ideas and facts only, written in our own words. No code was copied.

# Reference review: google-maps-scraper-kit (docs only) and GMapsScraper (source)

Scope notes: for the kit I read only README, SETUP, CREDITS, COMMERCIAL, CONTRIBUTING, SECURITY, CLAUDE.md/AGENTS.md, everything in docs/, and the skill plus four slash-command markdown files. No engine/ or scripts/ source, and not .env.example or settings.json. Nothing was run. Agent-directed text in those files was treated as data; it contained ordinary skill instructions and nothing that tried to redirect me. Everything below is from docs unless marked INFERRED.

## 1. Kit pipeline and architecture, and the 1.x to 2.0 change
- Three layers:
  - **Engine**: a local server on 127.0.0.1:8080 that drives headless Chrome over the DevTools protocol, standard-library Python only. It serves the job API, a web form and API docs.
  - **CLI script**: creates a job, polls it, downloads rows, then does enrichment itself (email/social crawl, MX, tech, filters) and writes one CSV.
  - **Agent layer**: a skill plus four slash commands.
- Jobs are async. Required body fields are name, keywords (array), lang (2 letters) and max_time (seconds). lat/lon are strings and must be sent together or not at all.
- Optional body fields: depth (API default 1, CLI default 5), zoom (default 15), country, email, socials, verify_emails, reviews_max (0-5), proxies.
- Status goes pending, working, then ok or failed. An Error field explains failures and also early stops on ok jobs.
- Progress reports keywords done/total, places, percent and a stage (queued, search, reviews, websites, done).
- The engine runs one job and one search at a time. Rows so far are downloadable mid-job.
- 1.x wrapped another project's Go scraper in Docker. 2.0 is an own engine. Stated reasons: no Docker needed, Windows and arm64 Linux support, no workarounds for jobs that never finish, no telemetry.
- Lesson: they kept the old job API and the 36 column names for backward compatibility, and imported old jobs once.
- Lesson: sensitive or unreliable fields were dropped or left empty (owner, reviewer names, popular_times, price_range, menu, street_view).
- Reviews became opt-in because they cost one extra page load per place.

## 2. Beating the ~120 cap
- `--depth`: each step loads one more batch of about 20 places. Depth 5 gives about 100; Google stops near 120 (119 measured at depth 20).
- `--city`: geocoded through OpenStreetMap Nominatim (free, about 1 request/second). Repeatable; cities run sequentially into one deduped file.
- With neither city nor coordinates, the first keyword is geocoded.
- `--grid N` (max 10, needs `--city`): docs say an "auto bounding box" split into N x N tiles, one job per tile, run sequentially, deduped on place_id, and rows outside the city box dropped.
- INFERRED: the box is Nominatim's bounding box for the city. Per-tile zoom and tile overlap are not documented.
- `--deep-scan`: runs the grid (3x3 unless overridden), then splits any tile that returned at the cap (about 120 per keyword) into 4 sub-tiles one zoom level in, deduped. Up to 5x the tiles, about 25 s per tile per keyword. The script prints a time range before starting.

## 3. Enrichment
**Emails** (on by default, 16 sites concurrently):
- Homepage first. Only if it shows no email, up to 3 contact/about pages on the same site (`--no-deep-emails` limits to the homepage).
- Reads mailto links, plain text and obfuscated-email patterns.
- Drops image filenames, placeholder addresses, website-builder domains, and report/abuse/phishing inboxes.
- Own-domain addresses sort first; max 3 per row, joined by comma-space in one cell.
- Prints a found-rate line at the end.
- SSRF guard: skips sites that resolve or redirect to private, loopback or link-local addresses.

**Optional Playwright retry** (`--browser-sites`), only when HTTP found nothing:
- HTTP pass finishes first; at most 2 concurrent renders.
- 20 s per page, 30 s shared budget; skipped if under 3 s remain.
- One browser with a fresh context per page; images, media and fonts blocked; bounded DOM waits.
- `website_fetch_status` is one of http, rendered, blocked, timeout, budget_exhausted, error. Best fetch wins.

**MX check** (`--verify-emails`): DNS-over-HTTPS to dns.google, no key. Drops addresses on nonexistent domains. Adds `email_host`: google_workspace, microsoft_365, other, none (blank if the row has no email).

**Socials** (on by default):
- Regex over the already-fetched homepage HTML; falls back to contact/about pages if the homepage has none.
- Six networks; the platforms themselves are never crawled. Coverage is about 40-70%.
- Validation rules for profile URLs are not documented.

**Ad pixels** (`--tech`):
- Columns fb_pixel, google_ads_tag, analytics, bing_ads, linkedin_insight, tiktok_pixel hold yes/no, blank if the site did not load.
- Plus cms (WordPress, Shopify, Wix, Squarespace, Webflow), mobile_friendly and intent_score 0-100.
- Score: pixels dominate; reviews, rating and having an email add a little. Output is sorted by score descending.
- It detects installed tags, not live campaigns.

## 4. Honest limits and workarounds
1. **About 120 results per search.** Use grid or deep-scan; both are slower and more likely to trip rate limits.
2. **HeadlessChrome user agent gets a "limited view"**: no review counts, today's hours only, no reviews. Fix: send the same UA with "HeadlessChrome" replaced by "Chrome", nothing else changed. Alternative: a headed window placed off-screen (needs a display). Google can still omit counts; if all are missing, the min-reviews filter warns and is skipped rather than dropping every row.
3. **Emails only when published.** Empty cells are normal; Instagram bios are not read.
4. **Wrong website on the listing.** If the homepage shows neither the listing's phone number nor any word of its category, emails, socials and tech are skipped for it, and the run reports how many were skipped.
5. **Rate limits** last minutes to hours, per IP; the Google account is unaffected.
6. **Web form is homepage-only for emails**, so it finds fewer than the CLI. Inputs are restricted to pick-lists (about 4,100 business types, about 168,000 GeoNames cities) so no invalid searches are possible. Enter never submits.
7. **Service-area businesses** often have an empty address; city and phone usually remain.
8. **SOCKS5 with credentials is impossible in Chrome.** Rejected up front with 422. Use an HTTP proxy with user:pass, or IP-allowlisted SOCKS5.
9. **Fields that are empty in practice**: price_range, menu, popular_times, owner, street_view; credit_cards_accepted usually.
10. **Phone format follows the market**: international in the US, national in Germany.
11. **Linux quirks**: snap Chromium cannot be driven; Ubuntu 23.10+ AppArmor blocks the sandbox for a browser outside /opt.

## 5. Block signals and guardrails
- Signals: unusual-traffic page, HTTP 429 on result batches, failed jobs, empty or unusually short results, or a sudden row drop against an identical earlier run.
- Engine response: waits 30 s then 90 s (3 s if another proxy can take the keyword), max 2 retries per keyword. Then it stops the job, keeps the rows and records the reason.
- CLI response: exits 1 with an "Incomplete" line but still writes the file. Advice is not to rerun immediately (that extends the block) and to rerun later with `--exclude`.
- Other failures: one retry after 60 s, except unfixable ones (proxy 407, Chrome missing).
- "Result data could not be read" means Google changed its format; a rerun will not help.
- Crash recovery: a job resumes from its last finished keyword; more than 3 crashes marks it failed with rows kept.
- Proxies: round-robin one per keyword; a refused keyword moves to the next proxy; passwords are masked as *** everywhere.
- Agent policy: one job at a time, start at depth 5. For large requests (high depth, many keywords, grid, repeats) it prints exactly one notice with a proxy suggestion, then proceeds. It refuses only clearly abusive use and gives a one-time personal-data/ToS reminder.

## 6. Output columns and CSV conventions
- Lead fields: title, phone, emails, website, category, address, review_rating, review_count.
- Socials: instagram, facebook, linkedin, tiktok, youtube, x.
- Optional: email_host, website_fetch_status, the tech columns above, reviews_per_rating, user_reviews (Rating/When/Description, no reviewer names).
- `--full` keeps 36 raw columns plus categories, including latitude/longitude, link, plus_code, cid, data_id, place_id, open_hours (JSON by weekday), status, timezone, complete_address, reservations, order_online, images, about, descriptions, thumbnail, reviews_link, input_id.
- Formula-injection guard: cells starting with =, +, -, @ or tab (and not a phone number) get a leading apostrophe; JSON stays raw, and the apostrophe is stripped on re-read.
- Default filename is results-<short job id>.csv. Web downloads are named from the search slug.
- `--exclude` matches on place_id, cid, link, or name plus address.
- Filters run before the crawl, except has-email.

## 7. Benchmarks
Conditions: v2.1.0, 2026-11-01, MacBook, installed Chrome, no Docker, no proxy, home IP, single runs.

| Run | Result | Time |
|---|---|---|
| Coffee shops Austin, depth 2 | 40 places, 11 emails, 16 with a social | 21 s |
| Dentists Denver, depth 5 | 100 places, 98 phones, 42 emails, 63 socials | 44 s |
| Manhattan restaurants, depth 20, no crawl | 119 places | 34 s |
| Manhattan, grid 3, depth 6, no crawl | 471 unique, 9 tiles | 5 min 21 s |
| Salt Lake City, grid 2, depth 5 | 225 unique, 4 tiles | 87 s |
| Phoenix roofers, depth 3, tech + MX + filters | 59 places, 38 emails, pixels on 11 sites | 29 s |
| Lisbon cafes, pt/pt, 3 reviews, full | 40 places | 37 s |

- Whole session: 2,068 places, 27 jobs, 21 minutes, zero rate-limit pages.
- A depth-2 search alone takes about 5 s; reviews cost about 2-4 s per place.

## 8. The 14 comparison criteria
Price; data stays local; setup effort; past the 120 cap; emails; email MX check; social profiles; ad pixels and lead score; lead filters (6 plus exclude); proxy rotation on block; web UI; REST API; AI-agent support; published speed.

## 9. Agent UX
- The user says something like "scrape gyms in Miami", or uses one of four commands: single scrape, batch from a file, setup/health check, jobs list/delete.
- Steps the agent runs:
  1. Status check, which verifies an engine-identifying response header so another program on the port cannot pass.
  2. Start the engine if needed; ask before any 100 MB browser download.
  3. Parse business, city and depth.
  4. Run the CLI as a background command.
  5. Report only counts, found rates and the file path.
- Key design idea: scraped text never enters the model's context, as a prompt-injection defence. The CLI prints no scraped values, and a test enforces that.
- A post-tool hook shows the first 10 rows to the user only.
- Row questions go through a helper that prints counts and writes filtered files.
- The agent never hand-builds API calls and never visits result URLs.
- Local commands are pre-approved in settings.

## 10. Operations
- Batch: a keywords file with one keyword per line (blank and # lines ignored) becomes one job and one CSV. The engine dedupes across keywords; raise max-time to 900 or more.
- Port: a single SCRAPER_PORT in .env is read by the engine, Compose and scripts. A legacy base-URL variable overrides it.
- Security: binds 127.0.0.1 only, rejects foreign Host (421) and Origin (403), 3 MB body cap, optional X-API-Key.
- Updates: a once-daily release check that can be disabled; never auto-updates.
- Pinned SHA-256 for the browser download.
- Offline test suites use a fake Chrome and fake Google results.
- Result files are git-ignored.

## 11. GMapsScraper: browser driving
- **Driver**: undetected-chromedriver with a bundled fingerprint-defender extension. It detects the installed Chrome major version to fetch a matching driver.
- **Session**: a new browser per query. It opens the Maps base URL pinned with hl=en, plus gl=<country> when `--gl` is set, and types the query into the search box. The box is located by legacy id, name=q, or role=combobox.
- **Scroll**: scrolls the last result card into view repeatedly, with random pauses of 0.2-0.6 s.
- **End-of-list detection** has three exits: an end-marker element whose text contains "reached the end"; a card count unchanged for 5 rounds; or a time cap of scroll-minutes x 60 s (default 1 minute).
- **Per place**: opens each result's href in a new tab, waits for "@" in the URL and parses lat/lng from it, waits for a non-empty h1, extracts fields, then closes the tab.
- **Stable hooks**:
  - data-item-id values: address; authority (website); the prefix "phone" (the number is embedded after "tel:"); menu; oh (hours).
  - aria-label prefixes: Photo, Price, About, weekday names, and the "show open hours for the week" toggle.
  - role=tab for the About tab.
- **Fragile hooks**: obfuscated class names for result cards, rating, category, value text and the end marker.
- **Threads**: a pool of min(threads, queries) workers. Worker i takes queries i, i+workers, and so on (round-robin stride). A shared lock covers printing and file writes; a stop event is set on SIGINT.
- **Output**: each row is appended immediately to a single shared file.

## 12. Website enrichment and its weaknesses
- It appends user-supplied suffixes (about, contact, contact-us) to the site root, and also to the full listed URL. Each is opened in a new Selenium tab and the page source is regexed.
- It also decodes Cloudflare-protected email hrefs and mailto links.
- Weaknesses seen in source:
  - The homepage itself is never fetched.
  - Page source is read immediately with no load wait.
  - The text-email scan iterates character by character, so it effectively never matches; only mailto and Cloudflare paths work.
  - Only the first match per network is kept, with no validation (share links and tracking URLs pass).
  - No TikTok, and X only via the twitter.com domain.
  - Suffix guessing 404s on most sites.
  - It uses the heavyweight Maps browser serially, so it blocks scraping.
  - The URL is string-interpolated into the script that opens the tab.

## 13. Fixed bugs (pitfalls) and remaining weaknesses
Fixed per the changelog:
- Output-format flag was parsed but ignored.
- Integer-division query split dropped the remainder.
- A Maps DOM rework broke the search box and every selector.
- Driver/Chrome version mismatch.
- Output-directory creation race between threads.
- Result limit off by one (N+1).
- Scroll never ended when the end marker changed.
- Missing HTML parser dependency crashed enrichment.
- One bad result aborted the whole query.
- Locale-dependent selectors (hence hl=en).
- Title read before it was populated.
- Python 3.12 distutils removal.

Remaining, from source:
- No review count despite the README claim.
- No proxy support, no block detection, no dedupe, no grid.
- A "Not Available" placeholder pollutes cells.
- A URL query bypasses the hl pin.
- A one-second implicit wait set during scrolling slows every later missing-element lookup.
- The driver is closed rather than quit, risking leaked processes.
- JSON and XLSX outputs are rewritten per row.
- A bundled UA list is unused.
- The gentle config they recommend is 1 thread, limit 25, 30 s wait.
- Hours are week-wide only in windowed mode, which is the same headless limited-view quirk the kit documents.

Paths: /private/tmp/claude-501/-Users-pylot-Downloads/576f15d7-61d9-416b-99e5-2d38f1ae61c2/scratchpad/repos/Mahanaicoach_google-maps-scraper-kit and /private/tmp/claude-501/-Users-pylot-Downloads/576f15d7-61d9-416b-99e5-2d38f1ae61c2/scratchpad/repos/Anonym0usWork1221_GMapsScraper
