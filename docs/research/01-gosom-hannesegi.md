# Research notes: gosom google-maps-scraper + hannesegi fork

> Read-only review of reference projects. Ideas and facts only, written in our own words. No code was copied.

Read-only review of gosom/google-maps-scraper and the hannesegi fork. Nothing was run. Everything below was read in source or docs unless marked (inferred). Array index paths are positions in Google's nested arrays.

## 1. Detailed (browser) mode
- **Search URL:** `https://www.google.com/maps/search/<urlencoded query>`. If both geo and zoom > 0 are set, `/@<lat>,<lon>,<zoom>z` is appended. Language is the `hl` query param. Navigation waits for DOMContentLoaded only; images are disabled.
- **Cookie consent:** an in-page script clicks the first button in a form whose action contains `consent.google`; otherwise it clicks the first button whose text contains "reject", "decline" or "ablehnen".
- **Feed:** waits 10 s for `div[role=feed]`. If absent, polls up to 5 s (every 150 ms) for the URL to contain `/maps/place/`, the single-result redirect, and treats that as one place.
- **Scrolling:** each iteration sets the feed's scrollTop to scrollHeight, waits in-page (500 ms first, 2000 ms after) and reads scrollHeight. An unchanged height means end of list. Between iterations there is an extra wait growing 1.5x from 150 ms, capped at 2 s. There is no check for the "end of list" text.
- **Depth** is the maximum number of scroll iterations (default 10).
- **Link harvest:** after scrolling, the hrefs of `div[role=feed] div[jsaction] > a` are collected; each becomes a place job (3 retries).
- **Place data:** every place page is opened. Data is not read from the DOM: the scraper reads `window.APP_INITIALIZATION_STATE[3]`, scans its members for an array whose element 6 or 5 is a string starting with `)]}'`, strips that prefix and parses the JSON. It polls every 200 ms for up to 30 s, with one reload and retry. The place array is root[6].
- **Index paths in the place array:** title 11; categories 13; address 18; website 7.0 (unwrapping `/url?q=`); phone 178.0.0; rating 4.7; review count 4.8; price 4.2; lat/lon 9.2/9.3; data_id 10; place_id 78; timezone 30; description 32.1.1; hours 203.0 (fallback 34.1); popular times 84.0; status 34.4.4 (fallback 88.0); plus code 183.2.2.0; structured address 183.1.{0,1,3,4,5,6}; about 100.1; images 171.0; reservations 46; order-online 75.0.x.2; menu 38; owner 57; per-star counts 175.3; inline reviews 175.9.0.0. CID is at root[25][3][0][13][0][0][1].
- Several paths carry dated fallbacks in comments, so the layout drifts.

## 2. Fast mode
- **Request:** GET `https://maps.google.com/search` with `tbm=map`, `authuser=0`, `hl`, `q` and `pb`, sent through a "stealth" HTTP client impersonating Firefox (inferred: TLS/header fingerprinting; that library is external).
- **`pb` concept:** a `!`-delimited protobuf-style string with a viewport block (constant distance value, lon, lat), a hardcoded 600x800 viewport, the zoom as a float, page size 20 (`7i20`), a result offset (`8i<offset>`), and a long fixed tail of feature flags.
- **Decoding:** drop the first line (anti-JSON prefix) and parse. The list is root[0][1]; its first element is skipped; each item's element 14 is a business array using the same index layout as the detailed place array.
- **Pagination:** offset advances by 20. It stops on a batch with fewer than 20 raw items, no new unique items, or depth reached.
- **Radius:** a client-side haversine filter (default 10 000 m). Each batch is sorted by distance, but the full output is not.
- **Requirements:** geo is mandatory and zoom must be 1–21.
- **Missing versus detailed:** individual reviews, per-star breakdown, owner, popular times, images/thumbnail, menu, price range, emails. The link is synthesised from place_id or CID and the plus code is computed locally.
- **Limits:** cannot combine with grid or resume.

## 3. Grid mode
- The bounding box is "minLat,minLon,maxLat,maxLon"; cell size is in km (default 1.0).
- Latitude step is cell/111.32 degrees; longitude step is cell/(111.32·cos(mid-latitude)).
- Cell counts are rounded up and the box is split into equal steps, so cells are at most the requested size.
- One browser search runs per (query × cell centre).
- Zoom is not derived from cell size. It is user-supplied (1–21, default 15; comments suggest 14–16).
- A code comment gives the motivation as a ~120 results-per-search cap.
- **Strict clipping** is a writer-side filter (inclusive edges); outside places are still scraped and then dropped.
- **Resume:** each cell gets a deterministic ID (SHA-256 of query plus cell coordinates). Strict-excluded places count as handled so a cell can complete. The box and strict setting must not change between runs.

## 4. Dedup
- **Detailed:** an in-memory set of FNV-64 hashes of the feed href, shared across all seeds in one run or one web job. Nothing persists across jobs.
- **Fast:** a per-query set keyed by place_id, then data_id, then title+address+coordinates.
- **Resume:** an identity set built from place_id, cid, data_id and link in the existing output file.

## 5. Email extraction
- Opt-in. Skipped when the website is empty or contains "facebook", "twitter" or "instragram" (a typo, so Instagram is not actually skipped).
- **Fetch:** plain HTTP GET, no JavaScript, no subresources, no retries, 10 s timeout, 2 MiB body cap, max 10 redirects, no HTTPS-to-HTTP downgrade.
- **Page policy:** homepage first. Only if it yields no emails, up to 3 same-site links are queued. Links whose path or text contains contact/contacts/kontakt/impressum rank first, then about/team/staff. Fetching stops at the first page with emails. Contact pages and their redirects must stay on the same host (the `www.` alias is allowed, port must match).
- **Finding:** `mailto:` hrefs first, then a regex over the body.
- **Filtering:** lowercase and trim; reject control characters, lengths outside 5–254, asset-like suffixes (.png, .jpg, .js, .css, .pdf and similar, to catch `name@2x.png`), and junk domains (sentry.io, wixpress.com, exceptions.doctolib.fr, vk-portal.net).
- **SSRF protection:** the hostname is resolved once; the request is rejected if any resolved address is non-public (private, loopback, link-local, CGNAT, documentation ranges, the Azure metadata IP, IPv6 outside 2000::/3, tunnelling ranges). The connection is then pinned to the validated IP, with correct SNI and Host, on every hop. Proxies are given numeric addresses, which prevents DNS rebinding.
- A failed email fetch never discards the business.

## 6. Extra reviews
- The place blob already carries a small inline sample (`user_reviews`).
- With the flag, response listeners are attached before navigation. They capture `www.google.com/maps/_/MapsWizUi/data/batchexecute` responses whose `rpcids` include the review RPC, decode the length-prefixed frames and `wrb.fr` envelopes, and detect a "limited view" flag.
- In parallel it clicks the Reviews tab and scrolls: 1 s per pass, 50 passes by default, or reviews/10 + 10 capped at 150. It stops after 5 passes with no growth or on the limited-view banner text. DOM cards are the fallback.
- Reviews are merged by review ID.
- `review_collection` reports status (complete, limited, partial), method (browser, dom, none), collected, expected and reason.
- The session is anonymous, so Google often serves only a sample.

## 7. Concurrency and job model
- **Job tree:** search, then place, then optional email chain. Priorities are email high, place medium, search low, so discovered work drains first.
- **`-c`:** documented as half the CPU cores, but the code computes min(cores/2, 1), so it is effectively 1.
- **Browsers:** pages-per-browser defaults to 1; pool size 0 means derived. A page is recycled after 2 uses and a browser after 200.
- **Exit:** a monitor cancels the run when all seeds are done and places completed ≥ places found. Inactivity exit is optional on the CLI and fixed at 3 min in web mode.
- **Resume sidecar:** `<results>.resume.json` holds a version and a sorted `completed_inputs` list, written atomically. An input is complete once its search finished and every discovered place was persisted. A truncated trailing record is repaired.
- **Proxies:** socks5, socks5h, http, https, from an inline list or a file. Browser-side rotation lives in the external scrapemate library (inferred). Email fetches pick a random proxy per request.
- **Distributed mode:** a Postgres queue with statuses new and queued, batches of 10, `FOR UPDATE SKIP LOCKED`, ordered by priority then age.

## 8. Web and REST API
- **Endpoints:** POST and GET `/api/v1/jobs`; GET and DELETE `/api/v1/jobs/{id}`; GET `/api/v1/jobs/{id}/download` (CSV); `/api/docs`.
- **Job fields:** name, keywords[], lang (exactly 2 characters), zoom, lat, lon (strings), fast_mode, radius, depth, email, extra_reviews, max_time (integer seconds in the API; the form takes a duration, minimum 3 min, default 10m), proxies[].
- **UI defaults:** lang en, zoom 15, depth 10, radius 10000.
- **States:** pending, working, then ok or failed.
- **Storage:** SQLite `jobs.db` with one `jobs` table (id, name, status, data as JSON text, created_at, updated_at). Results are one `<job id>.csv` in the data folder; the map view re-parses that CSV.
- **Worker:** polls every second and runs one job at a time.
- **Timeout:** max(60, seeds·10·depth/50 + 120) seconds, or max_time with a 180 s floor.
- The SaaS edition is a separate API (`X-API-Key`, `/api/v1/scrape`, Postgres queue, statuses pending/running/completed/failed).

## 9. CSV columns (37)
| Column | Meaning |
|---|---|
| input_id | query or custom ID |
| link | listing URL |
| title | business name |
| category | primary category |
| address | formatted address |
| open_hours | day to time slots |
| popular_times | day to hour to busyness |
| website | business site |
| phone | phone number |
| plus_code | location shortcode |
| review_count | total reviews |
| review_rating | average rating |
| reviews_per_rating | counts for 1–5 stars |
| latitude, longitude | coordinates |
| cid | decimal CID |
| status | open/closed text |
| descriptions | business description |
| reviews_link | link to reviews |
| thumbnail | thumbnail URL |
| timezone | business timezone |
| price_range | price level |
| data_id | hex feature id pair |
| street_view_url | Street View link |
| place_id | Google place id |
| images | image titles and URLs |
| reservations | booking links |
| order_online | ordering links |
| menu | menu link |
| owner | id, name, link |
| complete_address | borough, street, city, postal_code, state, country |
| credit_cards_accepted | card networks |
| about | attribute groups and options |
| user_reviews | inline sample |
| user_reviews_extended | extra reviews |
| emails | extracted emails |
| review_collection | collection outcome |

JSON output uses `web_site` and `description`, adds `categories`, and keeps the legacy `longtitude` key beside `longitude`.

## 10. Limits and lessons
- **Benchmark** (2026-11-22, "cafes in Rhodes", depth 3, concurrency 4, no proxies, 3 runs each):

| Mode | Median | Range | Businesses |
|---|---|---|---|
| Fast | 5.2 s | 4.9–6.0 s | 54–55 |
| Detailed | 22.6 s | 22.6–24.9 s | 28 |

- The two modes return different businesses and fields, so this is not a like-for-like speed test.
- A search is not a complete directory; the cap is roughly 120 per search, hence grid mode.
- Higher concurrency raises blocking; proxies help but are not a guarantee.
- The blob indexes shift (hours moved Nov 2025, status path died mid-2026), and review DOM selectors are dated.
- Anonymous review access is frequently limited.
- JavaScript-rendered emails are missed.
- Headless Chromium is heavy (the Kubernetes example requests 512Mi and 0.5 CPU per worker).
- An inactivity exit can masquerade as success.

## 11. Weak or missing — do better
- Dedup on the href string, per run only: use place_id or CID and persist it globally.
- No end-of-list text check, and no CAPTCHA, "unusual traffic" or block detection or backoff anywhere.
- The consent handler knows only three languages.
- Web jobs run serially, with no progress counts, no cancel, and no recovery of jobs stuck in "working" after a restart (no recovery code seen in the web runner).
- A timeout still marks the job "ok", and a seed-creation error leaves it "working".
- Results exist only as CSV: no per-place table, no cross-job querying, no JSON results endpoint.
- Grid and resume are not exposed through the web API; grid zoom is manual; fast mode cannot be combined with grid.
- Fast mode hardcodes the viewport and ignores the configured one.
- The email skip list is tiny and typo'd; there is no social-link or phone harvesting and no MX validation.
- No per-domain rate limiting or jitter.
- The `-c` default contradicts the docs.

## hannesegi fork (additions only)
- It is built on an older upstream snapshot. It lacks the SSRF-safe email client, contact-page fallback, resume, grid-strict, review response capture and fast-mode pagination.
- **Nearest-first:** computed only at view time in the map-modal handler. If the job has a non-zero lat/lon, each parsed CSV place gets a haversine distance (earth radius 6 371 000 m), exposed as `distance` (metres) and `distance_text` ("450 m" below 1 km, otherwise "1.20 km"), then stable-sorted ascending. The only caller is the view handler, so distance is not written to the CSV or returned by the REST API.
- **Centre-point bias:** no new mechanism. It is the upstream `@lat,lon,zoomz` URL, relabelled "Location & Nearest" in the form.
- **Map UI:** upstream already ships the Leaflet 1.9.4 modal (OSM tiles, markers with popups, side list, fit-bounds, click to zoom 16). The fork adds distance badges, a "sorted by nearest" title, a live text filter over title/address/category with an "N of M" counter, and view-time dedupe (place_id, then cid, then link, then title plus 6-decimal coordinates).
- **`API_ONLY=1`:** an environment variable that skips the HTML and static routes. The root returns a JSON service descriptor; the API, `/download` and `/api/docs` remain.
- **Routing:** a marketing landing page at `/`, with the dashboard moved to `/app`.

Key files, under `/private/tmp/claude-501/-Users-pylot-Downloads/576f15d7-61d9-416b-99e5-2d38f1ae61c2/scratchpad/repos/`:
- `gosom_google-maps-scraper/gmaps/job.go`, `place.go`, `entry.go`, `searchjob.go`, `multiple.go`, `emailjob.go`, `emailfetch.go`, `contactpages.go`, `reviews.go`, `review_capture.go`
- `gosom_google-maps-scraper/internal/safehttp/client.go`
- `gosom_google-maps-scraper/grid/grid.go`, `deduper/hashmap.go`
- `gosom_google-maps-scraper/runner/runner.go`, `runner/jobs.go`, `runner/resume/`, `runner/webrunner/webrunner.go`
- `gosom_google-maps-scraper/web/web.go`, `web/job.go`, `web/sqlite/sqlite.go`
- `gosom_google-maps-scraper/docs/benchmarks/README.md`
- `hannesegi_tools-google-maps/web/places.go`, `web/web.go`, `web/static/templates/job_view.html`
