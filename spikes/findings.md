# Phase 0 spikes: findings (S2, S1, field paths, S3)

Capture date 2026-11-27. Machine IP geolocates to Bangladesh: Google chose `gl=bd` on its own for every search.
Chrome 158 (installed), Playwright `channel="chrome"`, fresh browser context per run, no cookies carried over.
Every statement is tagged **OBSERVED** (with the evidence file under `spikes/captures/`, git-ignored) or **INFERRED**.

**Google request total: 4 browser navigations (limit 14), 25 direct HTTP requests (limit 40). No block signal at any point**
(no 429, no /sorry/, no unusual-traffic text, no reCAPTCHA iframe, no consent page). Ledger: `spikes/request_ledger.json`.
Browser runs also made their own background requests (tiles, logging, the scroll XHRs). These are logged but not counted as "direct HTTP".

---

## S2. What does the browser receive?

Runs: `captures/austin_headed/` (343 requests logged) and `captures/dhaka_headed/` (325 requests). Neither showed a consent page
(OBSERVED: `summary.json` `consent_buttons: null`, the landed URL equals the requested URL). The likely reason is the Bangladesh IP (INFERRED).
An EU IP would probably see one.

### a. Where does the first batch come from?

- **OBSERVED:** the first batch arrives over the network, not inline in the HTML. The HTML document (about 212 KB) contains
  `<link href="/search?tbm=map&authuser=0&hl=en&gl=bd&q=<query>&pb=!1s<query>!4m8...&sig=<server signature>" as="fetch" rel="preload">`
  in `<head>`. The business names do not appear anywhere in the HTML (checked in `dhaka_headed/document.html`).
- **OBSERVED:** the body of that preload `/search` response (resource type `other`, prefix `)]}'\n`) is byte-identical to the longest
  `)]}'`-prefixed string found in `window.APP_INITIALIZATION_STATE`, at `APP_INITIALIZATION_STATE[3]["tg"][2]`
  (`dhaka_headed/xhr_00_other_search.txt` == `embedded_state.txt`). So "embedded state" = the preload response, placed into the
  global by page JS. `APP_INITIALIZATION_STATE[0]` holds the camera `[[distance_m, lng, lat], null, [1024, 768], 13.1]`.
- **OBSERVED:** the embedded state holds **20 businesses** for both searches (Austin 20, Dhaka 20). In the off-screen run there were
  20 businesses plus 1 sponsored item (an `/aclk?...` ad entry without a data_id) at `root[64][0]`.
- Size: Austin 239 KB, Dhaka 205 KB of JSON.
- The research notes said the place array is `root[0][1][i][14]` (gosom fast mode). That is **not** where the records are today with the
  browser's own request flags. See S1-iii: the location depends on pb block 34.

### b. Which responses carry more business records while scrolling?

- **OBSERVED:** XHR `GET https://www.google.com/search` with query parameters
  `tbm=map, authuser=0, hl=en, gl=bd, pb=<long>, q=<query>, ech=<counter>, psi=<page-session id>`.
  Each response has the prefix `)]}'\n`, about 190 to 290 KB, and **20 businesses**. Three fired in each 12-step scroll run, with
  `pb ... !7i20!8i20`, `!8i40`, `!8i60` (`austin_headed/prefixed_responses.json`).
- **The paging parameter is pb token `8i<offset>`** (top-level field 8). Page size is `7i20`. The pb of the three pages differs only in
  `8i`, the per-request event counters inside block 22 (`!1s<ei>:52` → `:102` → `:151`), and block 50 (the filter chips echoed back
  from the previous response, which carry `ved` click tokens).
- **OBSERVED:** the browser adds a header `x-maps-bgkey` (about 1.9 KB, BotGuard-style attestation token) and `x-maps-diversion-context-bin`
  to these XHRs. The preload request does not have them (it uses `sig=` instead). The bgkey was never stored and never replayed.
- **Nesting:** the response is a JSON array of 72 elements. The businesses are at **`root[64][i][1]`** (a 260-element business array).
  `root[64][i][0]` is null. `root[0][0]` echoes the query, `root[1]` the camera, `root[7]` the page event id (ei).
  The same layout is used in the embedded state and in every scroll page (OBSERVED: 960/960 key-index presence checks agree).
- Other prefixed XHRs (`/maps/_/MapsWizUi/data/batchexecute`, `/maps/preview/pegman`, `/maps/preview/passiveassist`) are tiny
  (150 to 4,244 bytes) and contain no business records (OBSERVED).
- The ghostmap note "scroll XHRs carry no business records, only the first ~17-19 cards are in state" is **not true today** (OBSERVED).

### c. End of list and reach

- **OBSERVED:** in 12 scroll steps (1.5 to 2.5 s each) neither search reached the end. Cards rendered went 12, 18, 20, 26, 32, 38, 40, 46,
  52, 58, 60, 66 in both cities, with records fetched up to offset 60 (80 records). No "You've reached the end of the list" text appeared,
  so the end signal could not be observed in the browser within the 12-step limit.
- **OBSERVED via S1 replay (same request without a browser):** Austin `coffee shop` returns full pages at offsets 0 to 120, **5 records at
  offset 140**, and an empty response (1,793 bytes, `root[64]` is null) at offsets 160, 180 and 200. So Austin reaches **145** results.
  The sampled pages had 105 records with 104 unique data_ids, so there is at most a small duplicate rate (one repeat).
  Dhaka `restaurant` still returned 20 at offset 120, so it reaches **at least 140** (the end was not probed, to save budget).
- **INFERRED:** the reliable end signals for a collector are (1) a page with fewer than 20 records, then (2) a page with no `root[64]`.
  The end-of-list text exists in the UI per the research notes, but it was not seen here.

### d. Saved captures (raw, git-ignored)

`captures/{austin,dhaka}_headed/`: `embedded_state.txt`, `document.html` (Dhaka), `xhr_NN_*.txt` (every prefixed response),
`network_log.json` (every request: method, type, status, content type, body size, header names; long query values truncated),
`prefixed_responses.json` (the full pb for each prefixed response), `cards.json`, `summary.json`.
Scrubbed before writing: ei page ids → `EI_<sha8>`, ved tokens → `VED_REDACTED`, `psi`/`ech`/`sig` values and `x-maps-bgkey`
(only its length is kept). No cookies were captured (only header names are logged).

---

## S1. Can the paginated search be replayed without a browser?

**Yes (OBSERVED), with no cookies and only ordinary headers.** Script: `s1_replay.py`. Results: `captures/s1/results.json`.
The template is the browser's scroll-XHR pb with block 22 (ei references) and block 50 (echoed chips/ved) removed, without `psi`/`ech`,
and without `x-maps-bgkey`. Requests used `httpx.Client` with the cookie jar cleared before each request and `follow_redirects=False`.
No response set any cookie.

| experiment | status | records | notes |
|---|---|---|---|
| A_p1_off0 (ordinary headers) | 200 | 20 | same first 3 names as the browser's embedded state |
| A_p2_off20 / A_p3_off40 | 200 | 20 / 20 | same names as the browser's scroll XHR pages |
| A_off100, A_off120 | 200 | 20 / 20 | |
| A_off140 | 200 | **5** | short last page |
| A_off160, A_off180, A_off200 | 200 | 0 | 1,793 bytes, `root[64]` null; root[0] echoes query |
| A_size40_off0 (`7i40`) | 200 | **40** | page size is honoured up to at least 40 |
| D_p1_off0 (Austin template, Dhaka lat/lng/distance, q=restaurant) | 200 | 20 | Dhaka results (lat 23.75 to 23.81) |
| D_off100, D_off120 | 200 | 20 / 20 | |
| A_zoom16_off0 (distance / 4) | 200 | 20 | lat span narrows from 0.051 to 0.012 degrees, so the viewport matters |
| A_no_gl_off0 | 200 | 20 | identical to with `gl=bd` |
| A_ua_only_off0 (User-Agent header only) | 200 | 20 | full data |
| A_bare_headers_off0 (httpx defaults, UA `python-httpx`) | 200 | 20 | **limited view**: review_count 0/20, website wrapped in `/url?q=...&usg=`, no photos, different ranking |
| A_minimal_pb_off0 (only blocks 4, 7) | 200 | 0 | 3.3 KB, no list at all |
| A_keep_4_7_8_10_24 | 200 | 20 | records at **`root[0][1][1:][14]`** (the "legacy" gosom layout), no thumbnails |
| A_keep core+12 / core+12+37 / core+42..77 | 200 | 20 | legacy layout |
| A_keep core+12+34 / core+12+30+34+37 / core+12..37 | 200 | 20 | **`root[64]` layout** |

(i) **No cookies needed** (OBSERVED: 25/25 requests without a Cookie header returned 200 JSON).

(ii) **No special header needed.** `x-maps-bgkey`, `x-client-data`, `sec-ch-ua*`, Referer and Accept-Language are all unnecessary (OBSERVED).
But **the User-Agent decides between full and limited data**: the httpx default UA gets the limited view, and a normal Chrome UA string
gets full data (OBSERVED). This matches the headless finding in S3. Sending a normal Chrome UA is within the rules for direct HTTP; we never sent a
"HeadlessChrome" UA and never used TLS impersonation.

(iii) **Template**, with top-level pb fields (`!<field><type><value>`, where `m<n>` = a message followed by n flattened tokens):

| slot | pb token(s) | meaning | required? | evidence |
|---|---|---|---|---|
| CAMERA_DISTANCE | `4m8!1m3!1d<metres>` | camera distance; encodes zoom; = 27567.545 / cos(30.2672°) × cos(lat) × 2^(14 − zoom) | yes (viewport) | OBSERVED: formula reproduces the browser's Dhaka value 29208.542372413307 exactly; zoom-16 test narrows results |
| CENTER_LNG | `!2d<lng>` | centre longitude | yes | OBSERVED (Dhaka swap works) |
| CENTER_LAT | `!3d<lat>` | centre latitude | yes | OBSERVED |
| VIEWPORT_PX | `!3m2!1i1024!2i768` | viewport pixel size | kept constant | browser default for the window |
| FOV | `!4f13.1` | constant 13.1 (field-of-view degrees, INFERRED; gosom called it zoom) | kept constant | same value in both cities |
| PAGE_SIZE | `!7i20` | records per page | yes | OBSERVED 20 and 40 honoured |
| OFFSET | `!8i<n>` | result offset; omitted for page 1 | yes for paging | OBSERVED |
| FLAGS_10 | `!10b1` | unknown flag | kept | |
| FLAGS_12 | `!12m..` (60 to 63 tokens) | search feature flags incl. a 6m list of numeric experiments | kept | differs slightly between sessions/queries (6m31 vs 6m34) |
| FIELD_MASK | `!19m4`, `!20m65`, `!24m108`, `!26m4` | which record sub-fields/photo sizes to return | **24 required for any records** (OBSERVED: without it no list) | |
| UI_RECTS | `!30m28` | four screen rectangles occluded by UI | kept | |
| LAYOUT_34 | `!34m19` | response-format flags | **switches records from `root[0][1][1:][14]` to `root[64][i][1]`** | OBSERVED bisection |
| MISC | `!37m1!1e81!42b1!46m1!1e9!47m0!49m10...!59B..!61b1!67m5...!69i805!77b1` | misc flags | kept | |
| EVENT_IDS (session) | `!22m5!1s<ei>:<n>!2s1i:0,t:..,p:<ei>:<n>!7e81!12e22!17s<ei>:<n+1>` | page event id references | **not needed: removed** | OBSERVED |
| CHIPS_ECHO (session) | `!50m..` (filter chips with `9s<ved>`) | echo of previous response's chips | **not needed: removed** | OBSERVED |
| query | `q=<query>` (URL param, not pb) | search text | yes | |
| `psi`, `ech` (session) | URL params | page session id, counter | not needed | OBSERVED |

Session-specific vs stable: the ei token (block 22), `psi`, the ved tokens in block 50, `sig` on the preload URL and `x-maps-bgkey`
are per page load. The ei and psi differ between every fresh session (OBSERVED: distinct sha8 in each `summary.json`); none are needed.
The rest of the template was stable enough that a template captured from one Austin session replayed successfully for 25 requests
and for another city (OBSERVED). Block 12's experiment list differed between the Austin and Dhaka sessions (OBSERVED), so the flag set will drift.
**INFERRED:** ship one pinned template and detect drift with a canary, rather than trying to track Google's flags.

(iv) **Page size returned** = `7i` value (20 default, 40 accepted). **Past the end:** first a short page (Austin: 5 at offset 140), then 200 OK
with a ~1.8 KB body whose `root[64]` is null (not an error, not a 404). Fixtures: `search_last_page_austin_offset140`,
`search_past_end_austin_offset200`.

---

## Field-position verification

Script `verify_paths.py` (offline). It checks the 31 captured payloads (4 browser sessions plus the S1 replays), i.e. 665 record instances.
Buckets: `legacy` = records at `root[0][1][1:][14]` (pruned pb), `r64` = normal browser layout, `headless` = headless Chrome,
`pythonUA` = httpx default UA. "G" = gosom notes (01-gosom), "H" = ghostmap notes (03-ghostmap), "OBS" = found here.
**OBSERVED** for every cell (hits / records where value exists and passes a type check).

| field | path tried | austin|legacy | austin|r64 | austin|r64-headless | austin|r64-pythonUA | dhaka|r64 | verdict | example shape |
|---|---|---|---|---|---|---|---|---|
| place_id | G/H 78 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str |
| place_id | OBS 227.0.4 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str |
| data_id | G 10 / H 10 ('CID') | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str |
| data_id | OBS 227.0.0 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str |
| cid (decimal) | G root[25][3][0][13][0][0][1] (place page; tried on record) | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| kg_id | H 89 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str |
| name | G/H 11 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'Dear Diary Coffee' |
| categories | G/H 13 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | list[4] |
| result_type | H 88.1 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'SearchResult.TYPE_COFFEE' |
| address.full | G 18 (name-prefixed) | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'Dear Diary Coffee, 1212 Chicon St #103, ' |
| address.full | H 39 formatted | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. '1212 Chicon St #103, Austin, TX 78702, U' |
| address.lines | H 2.0 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. '1212 Chicon St #103' |
| address.lines | H 2.1 | 80/80 | 385/385 | 20/20 | 20/20 | 155/160 | yes | str e.g. 'Austin, TX 78702' |
| address.street | H 82.1 | 80/80 | 385/385 | 20/20 | 20/20 | 155/160 | yes | str e.g. '1212 Chicon St #103' |
| address.street | G 183.1.1 | 80/80 | 385/385 | 20/20 | 20/20 | 155/160 | yes | str e.g. '1212 Chicon St #103' |
| address.city | H 166 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'Austin, TX, United States' |
| address.city | G 183.1.3 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'Austin' |
| address.city | OBS 82.3 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'Austin' |
| address.postal_code | H/G 183.1.4 | 80/80 | 385/385 | 20/20 | 20/20 | 135/160 | yes | str e.g. '78702' |
| address.region | H/G 183.1.5 | 80/80 | 385/385 | 20/20 | 20/20 | 0/160 | yes | str e.g. 'Texas' |
| address.country_code | G 183.1.6 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'US' |
| address.country_code | H 243 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'US' |
| address.neighborhood | G 183.1.0 | 80/80 | 385/385 | 20/20 | 20/20 | 139/160 | yes | str e.g. 'East Austin' |
| address.neighborhood | OBS 14 | 80/80 | 385/385 | 20/20 | 20/20 | 139/160 | yes | str e.g. 'East Austin' |
| lat | G/H 9.2 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | float e.g. '30.2743717' |
| lng | G/H 9.3 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | float e.g. '-97.7201973' |
| phone | G/H 178.0.0 | 55/80 | 273/385 | 12/20 | 14/20 | 126/160 | yes | str |
| phone | H 178.0.3 digits | 55/80 | 273/385 | 12/20 | 14/20 | 126/160 | yes | str |
| website | G/H 7.0 | 71/80 | 345/385 | 17/20 | 0/20 | 56/160 | yes | str |
| website | H 7.1 domain | 71/80 | 345/385 | 17/20 | 19/20 | 56/160 | yes | str |
| rating | G/H 4.7 | 80/80 | 385/385 | 20/20 | 20/20 | 155/160 | yes | float e.g. '4.8' |
| review_count | G/H 4.8 | 80/80 | 385/385 | 0/20 | 0/20 | 155/160 | yes | int e.g. '683' |
| review_count | H fallback 4.3.1 text | 80/80 | 385/385 | 0/20 | 0/20 | 155/160 | yes | str e.g. '683 reviews' |
| price | G/H 4.2 | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| price | H 4.9.0 histogram | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| hours | G/H 203.0 | 77/80 | 365/385 | 19/20 | 20/20 | 139/160 | yes | list[7] |
| hours | G fallback 34.1 | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| status_text | G 34.4.4 | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| status_text | G fallback 88.0 | 47/80 | 222/385 | 10/20 | 11/20 | 31/160 | partly | str e.g. 'Lakeside coffee & desserts' |
| status_text | H 203.1.8.0 short | 77/80 | 365/385 | 19/20 | 20/20 | 139/160 | yes | str e.g. 'Closed' |
| status_text | H 203.1.4.0 full | 77/80 | 365/385 | 19/20 | 20/20 | 139/160 | yes | str e.g. 'Closed · Opens 7\u202fAM Fri' |
| plus_code | G 183.2.2.0 | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| timezone | G/H 30 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'America/Chicago' |
| description | G 32.1.1 | 41/80 | 160/385 | 8/20 | 8/20 | 0/160 | partly | str |
| reservation_url | G 46 | 0/80 | 8/385 | 0/20 | 2/20 | 11/160 | partly | list[1] |
| reservation_url | H 46.0.0 | 0/80 | 8/385 | 0/20 | 0/20 | 11/160 | partly | str |
| order_url | H 75.0 (entries) | 33/80 | 187/385 | 7/20 | 11/20 | 69/160 | partly | list[2] |
| order_url | G 75.0.x.2 (x=0) | 27/80 | 157/385 | 6/20 | 9/20 | 69/160 | partly | list[2] |
| order_url | OBS 75.0.1.2.0.1.2.0 | 5/80 | 19/385 | 1/20 | 4/20 | 10/160 | partly | str |
| menu_url | G 38 | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| thumbnail_url | G 171.0 images | 0/80 | 0/385 | 0/20 | 0/20 | 0/160 | no | null |
| thumbnail_url | H 37.0.0.6.0 | 0/80 | 345/385 | 0/20 | 0/20 | 157/160 | yes | str |
| attributes | G/H 100.1 | 80/80 | 383/385 | 20/20 | 20/20 | 38/160 | yes | list[1] |
| language | H 110 | 80/80 | 385/385 | 20/20 | 20/20 | 160/160 | yes | str e.g. 'en' |

Notes (OBSERVED unless marked):
- **Same record layout everywhere:** embedded state, scroll pages, plain-httpx replays and the legacy `root[0][1][i][14]` placement all use the
  same 260-element business array. Only the container path differs (pb block 34). Austin and Dhaka share the layout. Differences are
  data presence: Dhaka has no `183.1.5` region (0/160), fewer websites (56/160), postcode 135/160, no descriptions, and attributes 38/160.
- **ids:** `place_id` 78 (also 227.0.4). `data_id` ("0x…:0x…") 10 (also 227.0.0). The ghostmap notes call it "CID", but it is the data_id.
  The **decimal CID is not inside search records**. It equals `int(data_id.split(":")[1], 16)`: checked for 1 record against
  `root[16][3][0][4][0][0][1]` of the Austin state (the top-result knowledge panel). The gosom path `root[25][3][0][13][0][0][1]`
  is a place-page path and could not be tested: no place page was captured (to save navigations). 89 = Knowledge Graph id (`/g/…`).
- **name** 11. **categories** 13 (first = primary). 88.1 = `SearchResult.TYPE_*`.
- **address:** 39 = address without the name; 18 = "Name, address". `183.1` = `[neighborhood, street, street, city, postal, region, country_code]`.
  166 is "City, Region, Country" (not a bare city). 82.3 / 183.1.3 is the bare city. 14 = neighborhood. For places without a street address
  (Dhaka) the plus code appears in 2.0 / 82.1 / 183.1.1 / 18. That is the only place a plus code shows up in search records (6 of 160 Dhaka records).
- **lat/lng** 9.2 / 9.3. **timezone** 30. **language** 110.
- **phone** 178.0.0 (display, e.g. "+1 512-…" in the US, national form in BD), 178.0.3 (E.164 digits), 178.0.1 (variants with type), 178.0.5.0 (tel: URI).
- **website** 7.0 is the **direct URL in browser/Chrome-UA responses (0 of 489 wrapped)**. In the python-UA limited view, 7.0 is
  `/url?q=<site>&opi=…&sa=U&ved=…&usg=…` (19/20), so the unwrap step is still needed defensively. 7.1 = domain.
- **rating** 4.7, **review_count** 4.8 (text fallback 4.3.1 "683 reviews"). Both are missing review_count in headless/python-UA (limited view).
- **price** 4.2 / 4.9.0: no value in any record for these two queries. Cannot be confirmed or refuted (no price strings anywhere in the records).
- **hours** 203.0 = list of `[day_name, day_num, [y,m,d], [[slot_text, [[open_h],[close_h]]]], …, holiday note]` starting today.
  7 entries normally, **1 entry (today only) in headless**. G fallback 34.1 is always null.
- **status_text:** H 203.1.4.0 (full, "Closed · Opens 7 AM Fri") and 203.1.8.0 (short, "Closed") work. G 34.4.4 is always null.
  G 88.0 is **not** a status: it holds a short editorial highlight ("Lakeside coffee & desserts", "Dogs allowed").
- **description:** 32.1.1 long description and 32.0.1 short summary (OBS). Present only where Google has editorial text (Austin ~42%, Dhaka 0).
- **reservation** 46.0.0 URL (rare: 8/385 Austin, 11/160 Dhaka). **order** 75.0 = list of `[type_code, …]` entries.
  The provider URL sits deeper, e.g. 75.0.1.2.0.1.2.0. The G form `75.0.x.2` is the provider list, not a URL ("partly").
  Menu URL: 38 always null. A menu link was seen only as a website (7.0) or inside an order-online entry.
- **thumbnail** H 37.0.0.6.0 works (a `lh3.googleusercontent.com/grass-cs/…` photo). It is absent in legacy layout, headless and python UA.
  G 171.0 is always null in search records.
- **attributes** 100.1 = groups `[key, label, [[option_key, option_label, [enabled, …]]]]`.
- **Not stored / must be dropped by the parser:** 57 (owner block incl. owner account id), 157 (owner photo), 181.6 / 227.0.6
  (21-digit account-like id), 142 / 175 (review snippet / reviews), contributor data inside 37 and 72.
- Container paths reported in research: gosom fast mode `root[0][1]` skip first, `[14]`: **fails** for the browser's request
  (`root[0][1]` has 1 element). It works only if pb block 34 is omitted. Ghostmap's record test (element 10 matches "0x…:0x…") **works**.

**Tally of research-note paths:** 34 verified, 6 partly (H 166 semantics, 183.1.5 missing in BD, 32.1.1 sparse, 46 and 46.0.0 rare, G 75.0.x.2 not a URL),
6 failed (G 34.1 hours fallback, G 34.4.4 status, G 88.0 as status, G 183.2.2.0 plus code, G 171.0 images, gosom fast-mode container `root[0][1][i][14]`),
4 not verifiable here (G 4.2 price, H 4.9.0 price histogram, G 38 menu: no data in any record; G `root[25][3][0][13][0][0][1]` cid: place page only).

---

## S3. Headless "limited view"

Script `s3_headless_compare.py`. Austin search, first 20 records of the embedded state (payload) and first 20 result cards (DOM).
Result: `captures/s3_result.json`.

| mode | navigator.userAgent | review_count | rating | phone | hours (days) | website | thumbnail |
|---|---|---|---|---|---|---|---|
| headed (S2) | `Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36` | 20/20 | 20/20 | 12/20 | 19/20 (7 days) | 17/20 | 20/20 |
| headless (`headless=True`, new headless) | `... HeadlessChrome/158.0.0.0 Safari/537.36` | **0/20** | 20/20 | 12/20 | 19/20 (**1 day**) | 17/20 | **0/20** |
| headed, off-screen (`--window-position=-2400,-2400`) | same as headed (`Chrome/158`) | 20/20 | 20/20 | 12/20 | 19/20 (7 days) | 17/20 | 20/20 |

DOM cards agreed: review counts were visible on 20/20 cards headed and off-screen, and 0/20 headless (rating 20/20 in all modes).
The DOM heuristics for phone and website found 0/20 in every mode. These search cards do not show them, so DOM comparison is not meaningful for those
two fields (INFERRED, heuristic limitation). Headless scrolling produced 20 cards after 3 steps without a scroll XHR in the 3-step window, the same as headed at step 3.

**OBSERVED:** headless Chrome gets the limited view (no review counts, today's hours only, no photos). An off-screen headed window restores full data.
The python-httpx UA test in S1 shows the same limited view, which suggests **the trigger is the User-Agent string** rather than a deeper
headless fingerprint (INFERRED: one request, one search; the research note says the same).
**Recommendation:** run real headed Chrome (off-screen window on macOS; a virtual display such as Xvfb on a Linux server) for browser collection.
Do not run headless and do not rewrite the UA (spec rule: no UA spoofing). The browser path is needed less often if the fast path (ADR-0001) is adopted.

---

## Things not determined

- The cookie-consent flow (no consent page from a BD IP). The collector must still handle it; behaviour from an EU IP is unknown.
- The browser-side end-of-list text marker (not reached in 12 steps). The end was established via S1 instead.
- Dhaka's total result count (stopped at offset 120 to save budget).
- Place-page payload (`/maps/place/…`) and its paths (gosom root[6], CID at root[25]…). Not captured, to keep navigations low. No place-page fixture.
- Price-level paths (no priced records in these two searches).
- Which of the 19 tokens in block 34 matters, and how long a pinned template keeps working (needs a canary over days).
- Rate limits for the replay path: 25 requests at 3 to 6 s produced no block, but that says nothing about sustained volume.
