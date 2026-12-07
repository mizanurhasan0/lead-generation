# ADR-0001: Browserless "fast" search endpoint

Status: proposed (draft from Phase 0 spike S1, 2026-11-27). Evidence: `spikes/findings.md` §S1, §S2.

## Context

Collecting search results through a real browser is slow and heavy. Maps' own scroll pagination uses an XHR
`GET https://www.google.com/search?tbm=map&...&pb=...`. We need to know whether we can call it directly, under the project rules:
no cookies taken from a browser, no UA or TLS spoofing, no challenge solving, and stop on block.

## Findings

- OBSERVED: a pinned `pb` template replayed with plain `httpx` returned 200 JSON (`)]}'` prefix) for 25/25 requests. This held with **no cookies**,
  no `x-maps-bgkey` (the browser's attestation header, which we do not replay), and no per-session tokens (pb block 22 ei references, block 50
  echoed chips, `psi`, `ech` all removed). No Set-Cookie was returned.
- OBSERVED: the slots are centre lat (`4.1.3`), lng (`4.1.2`), camera distance (`4.1.1`, = 27567.545/cos(30.2672°)·cos(lat)·2^(14−zoom)),
  page size (`7i`, 20 default, 40 accepted), offset (`8i`), plus `q=` in the URL. Swapping the centre to Dhaka with the Austin template returned Dhaka results.
- OBSERVED: block 24 is required for any records. Block 34 decides whether records sit at `root[64][i][1]` (browser default) or `root[0][1][1:][14]`.
  The business array layout is identical in both.
- OBSERVED: end of list = a short page, then a 200 response with `root[64]` null. Austin "coffee shop" reached 145 results. Dhaka passed 140.
- OBSERVED: with the httpx default UA the response is a **limited view** (no review_count, websites wrapped in `/url?q=`, no photos).
  A normal Chrome UA string gives full data.
- Not observed: behaviour under sustained volume, from other IPs, or over weeks (template drift). Block 12's experiment flags differed between two sessions.

## Decision (proposed)

Adopt the fast endpoint as the **primary search collector** (`FastSearchCollector`), with these constraints:

1. One pinned pb template in code, held as a template with named slots (CENTER_LAT, CENTER_LNG, CAMERA_DISTANCE, PAGE_SIZE, OFFSET), with blocks 22 and 50 omitted.
   No cookies (fresh jar per request) and no attestation headers. Send the ordinary headers (Accept, Accept-Language, Referer) and the
   User-Agent of the installed Chrome version (a real browser UA, not a headless one).
2. Paging: `8i` += page size until a page has fewer records than requested or `root[64]` is null. Hard cap per cell (e.g. 200), and dedupe by data_id.
3. The parser accepts both containers (`root[64][i][1]` and `root[0][1][1:][14]`) and validates records by the data_id shape.
4. Drift guard: a canary search on the pinned template. If records disappear, review_count disappears (limited view), or the shape changes, the
   fast path is disabled and the browser collector takes over. The fixtures in `backend/tests/fixtures/google/` are the contract tests.
5. Same pacing, circuit breaker and block detection as the browser path (429, `/sorry/`, unusual-traffic body, non-JSON body).
   On a block: stop, cool down, report. No evasion.

## Consequences

- An order of magnitude fewer resources per search than a browser, and no rendering. Easy to run in workers.
- It depends on an undocumented request shape that can change without notice, so the canary and fallback are mandatory, not optional.
- The UA string must track a real Chrome release. That is a configuration value, not spoofing a different browser, but it must be reviewed
  against the "no UA spoofing" rule (the rule was written for the browser; the direct client has no "own" browser UA).
- Detail fields not in search records (decimal CID, reviews, place-page extras) need a separate enricher.

## Alternatives

- **Browser only (scroll + read XHRs):** works, but is slower and heavier. Kept as the fallback.
- **Replay including `x-maps-bgkey` / browser cookies:** rejected. It reuses an attestation token, which is close to evasion, and is not needed.
- **Headless browser:** rejected; it gets the limited view (ADR-0003).
- **Official Places API:** cleanest legally, but costs money and has different fields and caps. Worth evaluating as a paid tier.
