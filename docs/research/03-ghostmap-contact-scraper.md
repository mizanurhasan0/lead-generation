# Research notes: ghostmap + omkarcloud contact scraper

> Read-only review of reference projects. Ideas and facts only, written in our own words. No code was copied.

# Reference review: ghostmap + omkarcloud contact scraper

Read-only; nothing was run. One outside lookup: the PyPI metadata for `wappalyzer-python3` (licence check). Two README claims in ghostmap do not match its code — flagged in sections 1 and 2.

## Ghostmap (Chrome MV3)

**1. Reading Maps data without opening places**
- **Source.** A page-context script reads the global `APP_INITIALIZATION_STATE`, which Maps fills once at document load. It walks the object (depth cap 20, 200k-node budget, cycle detection) for the longest string over 1,000 chars starting with the anti-JSON prefix `)]}'`. It drops everything up to the first newline and JSON-parses the rest (~890 KB for a search, ~324 KB for a place page, ~32 KB on the bare homepage).
- **Record detection.** The parsed tree is walked recursively. A node is a business when its element 1 is an array longer than 10 whose slot 10 matches the CID shape (`0x` + 16 hex, colon, `0x` + 16 hex). Dedupe is by lowercased CID, first occurrence wins, cap 5,000.
- **Field positions inside that inner array:**
  - Identity: name 11; CID 10; place id 78; Knowledge-Graph id 89.
  - Geo: lat 9→2, lng 9→3; formatted address 39; full address 18; address lines 2→0 and 2→1; street 82→1; city 166; postcode 183→1→4; province 183→1→5; country 243; language 110; timezone 30; admin regions under 245→0.
  - Contact: phone subtree 178→0 (display 0, digits 3, tel URI 5→0, variants list at 1 where type 2 is international); website 7→0, domain 7→1; reservation URL/domain 46→0→0 and 46→0→1.
  - Categories: names 13; coded categories 76; result type 88→1.
  - Popularity: rating 4→7; review count 4→8 (fallback: parse the text at 4→3→1, stripping `.` and `,`); price text 4→2; price histogram 4→9→0; review snippet 142→1→0→1→0→0.
  - Hours/status: weekly hours 203→0; short status 203→1→8→0; full status 203→1→4→0.
  - Owner/media: owner name 57→1, owner id 57→2, owner photo 157; primary photo 37→0→0→6→0.
  - Other: amenities 100→1 (present when option 2→0 equals 1); order-online entries 75→0 (type code 4).
- **Drift defence.** Every read is null-safe and type-checked. A per-field list of candidate paths with validators counts when a fallback path wins. Canaries null implausible values: rating outside 0–5, country not two capitals, Italian postcode not five digits.
- **Scrolling — README is wrong.** The README says it captures payloads streamed while scrolling. The code says that interceptor was removed in v9.8: in a 60 s scroll it saw 99 XHRs and 3 fetches, none carrying business records. Only the first ~17–19 cards are in the page state; later cards exist only as DOM cards and are enriched per place (section 3).
  - Not from the repo: I believe Maps does send paginated search XHRs (`/search?tbm=map…pb=`) with the same prefix and array shape. Log all responses in Playwright to confirm before designing around either claim.
- **Anemic state.** Arriving at a search via in-page navigation leaves the homepage state. It detects this (state under 100 KB, no payload, fewer than 20 records, checked 1.5 s after URL change) and reloads once per query with query params stripped, max 2 reloads per tab. In Playwright, navigate straight to the search URL.

**2. Output columns**
The README says 49; the header list in code has 57, in this order:
Title, Category, Phone, Website, Email, Scrape Status, Partita IVA, Codice Fiscale, Opening Hours, Rating, Reviews, Address, Facebook, Instagram, Twitter, LinkedIn, Google Maps URL, Scraped At, Place ID, Description, Claim Status, Last Updated By Owner, Review Distribution, Review Themes, Knowledge Graph ID, Latitude, Longitude, Postcode, Comune, Province, Address (Formatted), Country Code, Timezone, Admin Regions, Category Names, Category Codes, Search Result Type, Price Range, Price Histogram, Open Status (Short), Open Status (Full), Hours Weekly, Reservation URL, Reservation Domain, Primary Photo URL, Owner Name, Owner ID, Owner Photo URL, Review Snippet, Service Options, Website Domain, Distance From Center (km), Out Of Radius, Partita IVA (Raw/Unvalidated), Order Online URL, Order Online Source, Credit Cards.
Scrape Status values: pending, success, skipped_invalid_url, scrape_failed, no_email.

**3. Detail enrichment**
- For a card with no phone, it parses the card's long-form href: CID after `!1s`, lat/lng after `!8m2!3d…!4d…`, feature id after `!16s`, place id after `!19s`.
- It then does a same-origin, cookie-carrying GET to `/maps/preview/place` with `hl`, `gl` and a `pb` parameter embedding those five values.
- A valid response is JSON content type with the `)]}'` prefix. Anything else (HTML, 429, 503) counts as a rate-limit signal.
- Parsing is regex over the raw body, not positional:
  - Phone: a quoted `+CC …` string, else a national form.
  - Address: a quoted street followed by a quoted "5-digit postcode, city, 2-letter province"; street-prefix words as fallback.
  - Website: first quoted http URL not on Google/ad hosts, under 300 chars, with `=` and `&` decoded.
  - Rating + count: a tuple of null-or-quoted-string, null, null, decimal, integer. Accepted only if exactly one distinct tuple has its count corroborated by a displayed "N reviews" string; ambiguous cases emit nothing.
  - Hours: the densest 600-char window containing all seven day names.
- Limits: concurrency 3, jitter 50–150 ms before each call, timeout 10 s, 2 retries with 2 s/4 s backoff. Three consecutive failures trip a kill switch; after 120 s one probe is allowed (success closes it, failure re-trips).
- Merge retries at 500/1000/2000 ms; queue of 200, expiry 30 s.

**4. Area search**
- Geocode: 13 hardcoded cities, then a runtime cache, then a "lat,lon" literal, then one Nominatim call. It prefers a settlement-type result over a boundary centroid.
- Grid: hexagonal packing with row height spacing × √3/2 and odd rows offset by half the spacing. Spacing is clamped up to 6.9 km (4 km assumed result radius × √3). A centre is kept only if centre distance + 4 km ≤ radius; if none survive, the origin is used. Points are shuffled.
- Search URL: keyword plus `@lat,lng,14z`, with ±0.0003° coordinate jitter.
- Caps: radius ≤ 200 km, spacing ≥ 5 km, 20 keywords, 1,000 grid points, 5,000 searches.
- Pacing: default 6 parallel popup windows (max 12; each tab is its window's active tab to avoid throttling). Gaussian 100–800 ms between opens, 3 s load wait, scroll steps 50–150 ms, max 200 scrolls, 300 ms between batches.
- Stop rules: 3 consecutive batches with fewer than 2 new businesses means saturated; 8 consecutive batches with no cards at all means broken (consent wall or selector rot), reported as a distinct reason.
- A zero-result cell is checked for "unusual traffic" / reCAPTCHA markers. Three hits open the breaker and the cell is marked not searched.
- Export drops rows whose haversine distance exceeds the radius, because Maps ignores the zoom hint.

**5. Email extractor**
- **Page policy.**
  - Coerce to https. Fetch the homepage and run sitemap discovery in parallel: robots.txt (3 s), then common sitemap paths by HEAD (2 s), same-host recursion only, keep URLs containing contact/about keywords, cap 50.
  - If the sitemap yields nothing, guess paths by language (inferred from TLD, subdomain or hostname words): `/contact`, `/contatti`, `/kontakt`, `/contacto`, `/about`, `/chi-siamo`, `/impressum` and similar.
  - Order: homepage (0), contact-like (1), about/team/impressum (2), other (3); sitemap beats guessed. Max 5 pages per site, plus up to 5 in-page links matching the keywords.
  - Early exit on a "high-confidence" email: local part starts with info/contact/hello/booking/support etc., or the email domain contains the site's name.
  - HTML over 5 MB is rejected. An empty or JS-only page falls back to rendering in a real tab.
  - The README's `/privacy` is not in the code.
- **Sources.** mailto links (including URL-encoded), visible text, data attributes, raw HTML, de-obfuscated text (bracketed/braced at/dot, Italian/Spanish variants), and Cloudflare-protected addresses.
  - Cloudflare decoding: the hex payload (from the `data-cfemail` attribute or the `/cdn-cgi/l/email-protection#` fragment) has the XOR key as its first byte and each later byte is one character XOR the key. Payload capped at 512 chars; the result must look like an email.
- **Filters.**
  - File extensions (png/jpg/gif/svg/webp/ico/css/js/fonts) and the `@2x` / `@3x` retina-image pattern.
  - A domain blacklist matched by suffix, never substring: example/test/placeholder domains including Italian ones, wix/wixpress, sentry, google, cloudflare, amazonaws, form/mail services, theme demos.
  - noreply, postmaster, mailer-daemon, privacy, dpo, gdpr, legal.
  - 20+ hex-char local parts (tracker/Sentry ids — the only "tracking" filter; nothing pixel-specific exists).
  - Local part over 40 chars, single-character or purely numeric local parts, `www.` in the domain, total length over 254.
- **Repairs.**
  - Strip fused prefixes: phone digits, a 16-char Italian tax code, an 11-digit VAT.
  - Cut glued TLD garbage (`.comtel` → `.com`), longest TLD first.
  - Dedupe treats Gmail dots as insignificant.
- **Ranking.** There is none beyond the early-exit test and discovery order. A confidence score of 45, priority prefixes and a free-mail list are defined in config but never used. Cap 10 emails per business.
- **Throttling.**
  - Gaussian delay mean 1.2 s, σ 0.4 s; 5 concurrent.
  - Burst of 15 then a 15 s cooldown.
  - 2 s minimum between same-domain requests; token bucket of 5 requests per domain per minute.
  - Retry budget 10 per domain per hour; backoff 1 s base, 30 s max, ±25%.
  - Fetch timeout 30 s.

**6. Phones and CSV**
- Phones:
  - Already `+`-prefixed: untouched.
  - Ten digits starting with 3: `+39` prepended.
  - 06/07 + 8 digits: Italian landline by default; French mobile only if the country is passed explicitly.
  - German 015/016/017, Spanish 6/7 + 8 digits, UK 07 + 9 digits: country prefix added.
  - Everything else is preserved verbatim, including the leading 0.
- CSV:
  - Phone and VAT cells are written as a quoted Excel text formula (equals sign plus the value in quotes, inner quotes doubled) so `+` and leading zeros survive.
  - Every other cell: newlines become spaces, NULs are removed. If it starts with `=`, `+`, `-`, `@`, tab, `|`, `%`, `!`, `^` or a DDE pattern, an apostrophe is prefixed. Cells containing a comma or quote are quoted and doubled.
  - UTF-8 BOM; columns are append-only.

**7. Anti-detection**
- **Fingerprints.** About 50 profiles: 10 hand-curated plus generated browser × OS × locale combinations. Coherence rules:
  - UA major version equals the client-hint version.
  - Mobile flag and platform agree.
  - Firefox and Safari send no client hints.
  - Accept-Language q-values strictly decrease.
  - Timezone follows locale; screen size follows device type.
  - A code comment admits this is irrelevant for real browser windows; it is used only for website fetches.
- **Session pool.** 20 sessions; rotate after 30 uses, error score 3, or 30 minutes. 429 and 407 retire a session immediately; 401/403/503 add error score; success decrements it. Pick the least-used and least-errored; LRU eviction; persisted every 30 s.
- **Circuit breaker (per domain).**
  - Opens after 5 consecutive failures.
  - Cooldown by cause: Cloudflare or CAPTCHA 5 min, 403 2 min, 429 1 min, 503 30 s, empty HTML 30 s, connection error 20 s, timeout 15 s, default 3 min.
  - After cooldown: half-open with 2 trial requests. Success closes and resets; failure or exhaustion re-opens with cooldown ×2, capped ×16.
  - Entries expire after 1 hour; max 1,000; state persisted.
  - A Cloudflare challenge needs at least 2 of ~27 markers on a page under 50 KB without substantial content.
  - Empty HTML triggers render fallback and does not count as a failure.
- **Autoscaler.** Concurrency 1–5, starting at 3. +1 every 10 s if success ≥ 90% over the last 20 results; −1 every 5 s if below 70% or the system is overloaded (memory 80%/90%, tab count). 30 s error cooldown.
- **Queue breaker.** 10 consecutive failures pause the queue for 60 s.

**8. Webhooks**
- Events: business.added, business.updated, email.scraped, export.completed, scraping.started, scraping.completed.
- POST with 10 s timeout, event and delivery-id headers, optional HMAC-SHA256 signature header; max 10 hooks.
- URL rules:
  - https only; hostname must contain a dot; no `localhost`; no punycode.
  - Banned IPv4 literals: 0/8, 10/8, 127/8, 169.254/16, 172.16/12, 192.168/16, 100.64/10, the documentation and benchmark ranges, 224 and above.
  - IPv6 is properly parsed and fails closed: loopback, unspecified, link-local, unique-local, site-local, multicast, v4-mapped/compatible, NAT64, 6to4 (embedded IPv4 re-checked), Teredo, documentation.
  - Validated at registration, at startup (stored hooks purged) and again at send time.
- Gaps: no DNS-resolution pinning (acknowledged in the code); I saw no redirect restriction.

**9. Pitfalls to design against**
- Read-modify-write races on counters and breaker state: serialise them.
- State lost on worker restart: persist queue and breaker atomically.
- A breaker that never recovers, or opens on one transient failure because half-open logic ran before the threshold was reached.
- Failures counted twice, tripping too early.
- Enrichment overwriting good data with null, or resurrecting stale values. Merge socials as a set union; re-enqueue failed saves.
- Falsy-default bugs that discard legitimate 0, empty string or false.
- First-regex-match grabbing a neighbour's rating, or digits from the business name: require corroboration, otherwise emit nothing.
- Review prose matching address or hours patterns.
- Two export paths that diverged (13 vs 57 columns; a status that said "success" beside an empty email cell): use one generator and derive status from the filtered value.
- Substring blacklist matching dropped legitimate domains.
- Bulk exports silently clamped to 1,000 rows.
- Abandoned grid cells counted as completed.
- Empty sea cells mistaken for saturation.
- A reload loop keyed on a mutable URL.
- Quadratic regexes on oversized input: add length guards.
- Optional fields tripping the breaker.

## Omkarcloud contact scraper (Python)

**10. Crawl modes**
- `homepage`: the seed page only.
- `key_pages` (the Python default; the dashboard defaults to deep): homepage plus the first wave — up to 6 links scoring ≥ 60.
- `deep`: up to 20 pages, depth 2, 40 fetch attempts.
- All modes: 120 s wall clock per site; stop after 5 consecutive failures.
- Link score = keyword bucket + 20 if in footer + 10 if in nav − 10 × depth. Buckets match whole path segments or the whole anchor label (≤ 30 chars), never substrings:
  - 100: contact / kontakt / get-in-touch
  - 90: impressum / imprint / legal-notice
  - 80: about / team / company / who-we-are
  - 70: careers / jobs / blog / news
  - 60: support / help / locations / offices
  - 40: privacy / terms
  - 10: anything else
- Scope: same registrable domain, so subdomains are included (offline public-suffix snapshot); off-site redirects are dropped.
- Skipped: asset extensions, and login/cart/search/tag/category/pagination/date-archive paths.
- Dedupe key: https, no `www.`, no trailing slash, tracking params removed, query sorted.
- Seed: the typed host and its www-flip are probed concurrently, then http.
- Concurrency: one shared 24-thread fetch pool. Wave 1 is ≤ 6 pages; later waves take the whole remaining budget. Browser-rendered mode is strictly sequential.

**11. Fetch strategy**
- First attempt: a Chrome-TLS-impersonating HTTP client with keep-alive, Google referer, 15 s timeout, 3 MB HTML cap, non-HTML blanked, cached DNS pre-check.
- Escalate as "blocked" when:
  - status is 403, 429 or 503; or
  - the raw HTML contains a case-sensitive vendor marker: the Cloudflare "Just a moment..." title, the PerimeterX human-verification sentence, the Incapsula token, the Akamai container id, or the DataDome inline variable.
- Escalate as "csr" when:
  - HTML is under 5 KB with an app-shell mount (root / __next / app ids, reactroot, ng-app) and fewer than 5 links; or
  - a noscript "enable JavaScript" banner appears and visible text is under 200 chars; or
  - HTML is over 20 KB (or has scripts and fewer than 3 links) with visible text under 200 chars.
- Escalation is sticky per site. Budget: max 6 browser escalations per crawl; none started with under 10 s left (35 s for Cloudflare).
- Two browser pools:
  - Headed stealth Chromium for blocked sites. After one full navigation earns cookies, later pages use in-page fetch.
  - Headless with images/media/fonts/CSS aborted for CSR sites: networkidle capped at 2 s, settle budget 8 s.
- Turnstile, as an idea: only on pages positively identified as Cloudflare's own interstitial (challenge header, inline challenge config, or title plus challenge script). It polls every 500 ms for up to 25 s and clicks the checkbox at 3 s and then every 4 s, max 4 times. Outcomes are cleared, timeout, or refused (terminal; cookies cleared).
  - Design note: automated challenge clicking is a ToS/legal exposure. The safer equivalent is to stop at detection and return the `blocked:` error.
- Proxy: one env var, applied to the browser pools only.
- Error handling: every failure becomes a short prefixed error string (`dns:`, `timeout:`, `ssl:`, `blocked:` …) inside the same output schema, so a batch never dies.

**12. Email extraction**
- Sources: mailto hrefs (query stripped), Cloudflare `data-cfemail` and protection-link fragments (same XOR scheme), flattened visible text, and a de-obfuscated copy.
  - Text flattening joins inline tags without separators so split addresses reassemble.
  - De-obfuscation: fullwidth @ and dot lookalikes; bracketed at/arobase/dot/punkt; spaced "at … dot" only when the whole region then fully matches an email.
- Not read: JSON-LD, attributes other than cfemail, script contents.
- Validation: full match of an RFC-style pattern, lowercased.
- Dropped:
  - asset-extension endings;
  - local part over 64 chars or containing a 24-hex run;
  - non-alphabetic TLD;
  - placeholder local parts by exact match (youremail, name, firstname.lastname, test, example, noreply …);
  - blocked domains by suffix (example.*, test.*, domain.com, email.com, company.com, acme.com, sentry.io …).
- Tokens over 320 chars are removed before scanning.

**13. Phones**
- Candidates: `tel:` / `callto:` / `phone:` hrefs; WhatsApp numbers from the socials pass; a wide set of digit-group patterns (≥ 7 digits); and libphonenumber's text matcher at VALID leniency.
- Pre-filters: dotted/slashed dates are blanked; ISO dates skipped; numbers preceded within 28 chars by registry labels (VAT, HRB, CVR, SIRET, ABN, EIN …) skipped.
- Default region: the site's ccTLD via a 31-entry map; generic TLDs give none.
- Acceptance: parse without region first, then with the region. A region-parsed number is accepted only if it came from an href or was confirmed by the matcher.
- Output: E.164. An href number that fails validation but fits the phone shape is kept as cleaned digits. National and E.164 forms of one number are folded.

**14. Socials (17)**
- Platforms: LinkedIn, X/Twitter, Instagram, Facebook, YouTube, TikTok, Pinterest, Discord, Snapchat, Threads, Telegram, Reddit, WhatsApp, GitHub, Bluesky, Medium, Calendly.
- Two passes: platform regexes over the first 1.5 MB of raw HTML (plus a copy with escaped slashes unescaped, which catches JSON-LD `sameAs`), then over resolved anchors to attach href and footer flags. GitHub counts from anchors only.
- Each hit is canonicalised by a per-platform parser:
  - strip www/m/mobile and tracking params; unwrap Facebook's outbound redirector;
  - reject reserved first segments (share, sharer, intent, login, hashtag, explore, post/reel/pin content paths, any `.php` other than profile, bare `youtu.be`);
  - validate handle charset and length;
  - rebuild one canonical URL (x.com, wa.me, discord.gg, owner-level GitHub, profile-level Pinterest/Calendly).
- Site-builder vendor handles (wix, shopify, wordpress, squarespace …) are dropped unless the site is that vendor.

**15. `is_likely_official`**
- It is simply rank 0 of each list after scoring; exactly one per non-empty list.
- Score:
  - sum of page weights over the distinct pages where it was found (homepage 5, contact 4, about 3, other 1);
  - +3 if seen on the homepage; +2 if in a footer; +2 if from an href.
- Type bonus:
  - Emails: +4 if the registrable domain equals the site's, +1 for a generic local part, −2 for free-mail.
  - Phones: +2 region match, +2 again for href.
  - Socials: +4 if the handle equals the domain label, +2 if one contains the other or similarity ≥ 0.75.
- Ties go to first seen. Lists are capped at 100 entries with 10 sources each.

**16. Technology detection**
- Uses the `wappalyzer-python3` package and its bundled fingerprint JSON. Per PyPI it is GPLv3 and a fork of python-Wappalyzer, so it must not be vendored into a non-GPL codebase.
- Signals come from that engine: headers, meta tags, script src, cookies, HTML patterns, with versions and categories. This list is inferred from the library; the engine source is not in the repo.
- Up to 4 pages per site: homepage with headers, first contact page, first careers page, first blog page, else the largest page. HTML truncated to 400k chars because of catastrophic backtracking. 30 s wait. Any failure yields an empty list.

**17. Output schema and weaknesses**
- Keys: `domain`, `title`, `description`, `emails`, `phones`, `linkedins`, `twitters`, `instagrams`, `facebooks`, `youtubes`, `tiktoks`, `pinterests`, `discords`, `snapchats`, `threads`, `telegrams`, `reddits`, `whatsapps`, `githubs`, `blueskys`, `mediums`, `calendlys`, `technologies`, `error`.
- Contact items: `value`, `sources`, `is_likely_official`. Technology items: `name`, `versions`, `categories`.
- Weaknesses:
  - No robots.txt handling, no sitemap use, no per-host delay.
  - No JSON-LD or structured-data email/phone/address parsing; no contact-form or address extraction.
  - The official flag is forced onto rank 0 even when evidence is weak — there is no threshold or confidence value.
  - No MX or deliverability check.
  - Region guessing fails on .com sites, so national-format text numbers are lost.
  - Role addresses like `mail@` and `email@` are discarded as placeholders.
  - The proxy does not cover the HTTP client.
  - The DNS cache never expires.
  - No pages-crawled or timing metadata in the output.

## Files worth opening
Under `/private/tmp/claude-501/-Users-pylot-Downloads/576f15d7-61d9-416b-99e5-2d38f1ae61c2/scratchpad/repos/`:
- `uppifyagency_ghostmap/content/gmb/maps-state-watcher.js`
- `uppifyagency_ghostmap/content/gmb/detail-fetcher.js`
- `uppifyagency_ghostmap/background/area-search.js`
- `uppifyagency_ghostmap/background/email-scraper-v2.js`
- `uppifyagency_ghostmap/background/data-exporter.js`
- `uppifyagency_ghostmap/lib/` — `EmailExtractor.js`, `CircuitBreaker.js`, `SessionPool.js`, `ExportAPI.js`, `config.js`
- `omkarcloud_website-email-contact-scraper/src/contact_scraper/` — `crawler.py`, `fetcher.py`, `aggregate.py`, `extract_emails.py`, `extract_phones.py`, `extract_socials.py`, `tech_detect.py`
