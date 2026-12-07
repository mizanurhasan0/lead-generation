# Phase 0 spikes: Google Maps search data (S1, S2, S3)

Throwaway experiments. Not shipped. Full answers with evidence are in [findings.md](findings.md).
Decisions are drafted in `docs/adr/0001`, `0003` and `0004`.

## Request counter (all scripts share it)

| kind | used | limit |
|---|---|---|
| Browser navigations to Google Maps | **4** (S2 Austin, S2 Dhaka, S3 headless, S3 off-screen) | 14 |
| Direct HTTP requests (httpx) | **25** (all S1) | 40 |
| Block signals (429, /sorry/, unusual traffic, CAPTCHA) | **none** | stop on first |

`budget.py` enforces this in code. Every navigation or request first calls `Budget.nav()` / `Budget.http()`, which sleeps 3 to 6 s since the
previous call, increments a persistent counter in `request_ledger.json`, and aborts when the limit would be exceeded. On any block signal it records
it, stops, and every later script refuses to start. Run `python3 budget.py` to print the current counts.

## Scripts

Run from `spikes/`, using the installed Google Chrome (no browser download):

```
uv run --with playwright --with httpx s2_browser_capture.py austin dhaka   # S2: 1 navigation per city, headed
uv run --with playwright --with httpx s1_replay.py [EXPERIMENT ...]        # S1: plain httpx replay; skips experiments already in captures/s1/results.json
uv run --with playwright --with httpx verify_paths.py                      # offline: index-path table from captures
uv run --with playwright --with httpx s3_headless_compare.py [--offline]   # S3: headless (+ off-screen if limited); --offline recomputes only
python3 make_fixtures.py                                                   # offline: trimmed fixtures -> backend/tests/fixtures/google/
```

Helpers: `mapsbrowser.py` (shared capture: request/response log, embedded state, scroll, cards), `pb.py` (parse, edit and serialize the `!`-delimited
`pb` parameter), `scrub.py` (replaces session ids before anything is written), `budget.py`.

`captures/` holds raw payloads and logs. It is git-ignored (`.gitignore`). Session ids are scrubbed and cookies or `x-maps-bgkey` are never written.

## Findings summary

- **S2.** The first 20 results come from a `<link rel=preload>` fetch of `/search?tbm=map…&sig=…`, whose body becomes
  `APP_INITIALIZATION_STATE[3].tg[2]`. While scrolling, XHR `GET /search?tbm=map&authuser=0&hl&gl&pb&q&ech&psi` returns 20 more businesses
  per page. The offset is pb token `8i<n>` and the page size is `7i20`. Responses use prefix `)]}'\n` and records sit at `root[64][i][1]`.
  12 scroll steps reached 66 cards and offset 60 in both cities, with no end marker.
- **S1.** The scroll request replays from plain httpx with **no cookies, no bgkey and no session tokens** (block 22, block 50, psi and ech removed).
  It needs a normal Chrome User-Agent: the httpx default UA gets a limited view. Changing centre lat/lng/distance returns the other city's results.
  Page size 20 (40 accepted). Austin ends at 145 results (short page of 5, then an empty `root[64]`). Pb block 24 is required for records, and
  block 34 moves them from `root[0][1][1:][14]` to `root[64][i][1]`.
- **Paths.** 34 research-note paths verified, 6 partly, 6 failed, 4 not verifiable. Layout is identical across embedded state, scroll pages,
  replay and both countries.
- **S3.** Headless Chrome (UA `HeadlessChrome/158`) gets a limited view: review_count 0/20 (vs 20/20), hours for today only, no thumbnails.
  A headed off-screen window restores full data. Recommendation: headed Chrome only.
