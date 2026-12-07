# ADR-0004: Where search results come from when scrolling (pagination data)

Status: proposed (draft from Phase 0 spike S2, 2026-11-27). Evidence: `spikes/findings.md` §S2, field table.

## Context

Research notes disagreed. One said scroll XHRs carry the same business arrays. Another said they carry no records, that only the first ~17-19
results are in page state, and that later cards must be opened one by one. This decides whether the browser collector must open every place.

## Findings

- OBSERVED: the first 20 records come from a `<link rel=preload as=fetch>` request to `/search?tbm=map…&pb=!1s<query>…&sig=…`.
  Its body is the `)]}'`-prefixed string at `APP_INITIALIZATION_STATE[3].tg[2]`. The HTML itself holds no records.
- OBSERVED: each scroll fetch is `GET /search?tbm=map&authuser=0&hl&gl&pb&q&ech&psi` with pb `!7i20!8i<offset>` (20, 40, 60, …).
  Each returns **20 full business records** at `root[64][i][1]`, in the same 260-element layout as the embedded state.
- OBSERVED: 12 scroll steps reached offset 60 (80 records, 66 cards rendered) in both cities, without the end marker. Via replay,
  Austin ended at 145 (short page, then empty `root[64]`).
- OBSERVED: entries in `root[64]` can be sponsored ads (no data_id, an `/aclk` link) and must be skipped.
- OBSERVED: search records already contain nearly all `Place` fields: ids (place_id, data_id; decimal CID derivable), name, categories,
  structured address, lat/lng, phone, website (direct), rating, review_count, 7-day hours, status text, timezone, description (when Google has one),
  reservation/order links, thumbnail and attributes. Not present: price level (none seen), menu URL, plus code (except as an address substitute).

## Decision (proposed)

The browser collector reads **network responses, not the DOM**. It takes the embedded state (or the preload response) for page 1, and
intercepts every `/search?tbm=map` response while scrolling. It parses records with the same parser as the fast path (ADR-0001). It does **not**
open place pages for fields that are already in search records. Opening place pages becomes an optional detail enricher for missing fields only.
End of list = a short page, an empty `root[64]`, the end-of-list text, or no growth after N scroll steps (whichever comes first).

## Consequences

- One parser and one set of fixtures serve both the fast and browser collectors.
- Far fewer navigations per search (1 instead of 1 + N places), which lowers block risk.
- The collector depends on Playwright response interception and must cope with Maps changing the XHR path or prefix (canary).
- The DOM is used only for scrolling and for detecting the end, consent, and block pages.

## Alternatives

- **DOM scraping of cards:** cards do not show phone or website, and DOM selectors drift. Rejected as the primary source.
- **Open every place page:** about 20 times more navigations. Kept only as a targeted enricher.
- **Read only the embedded state (20 results):** too few. Rejected.
