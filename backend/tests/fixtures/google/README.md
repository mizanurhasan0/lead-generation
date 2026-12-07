# Google Maps fixtures (trimmed real payloads)

Captured 2026-11-27 by the Phase 0 spikes (`spikes/`, see `spikes/findings.md`). Built by `spikes/make_fixtures.py`.
Each `.txt` is the exact response body: the anti-JSON prefix `)]}'` + newline, then a 72-element JSON array.
Each has a `<name>.meta.json` with query, centre, source, record layout, record count and what was trimmed.

| file | source | records | layout |
|---|---|---|---|
| `search_state_austin.txt` | embedded state (= preload `/search` body), headed Chrome, "coffee shop" Austin | 5 | `root[64][i][1]` |
| `search_state_dhaka.txt` | embedded state, headed Chrome, "restaurant" Dhaka | 5 | `root[64][i][1]` |
| `search_page_austin_offset20.txt` | scroll XHR page (pb `8i20`) | 5 | `root[64][i][1]` |
| `search_page_dhaka_offset20.txt` | scroll XHR page (pb `8i20`) | 5 | `root[64][i][1]` |
| `search_last_page_austin_offset140.txt` | plain-httpx replay, short last page (really 5 records) | 5 | `root[64][i][1]` |
| `search_past_end_austin_offset200.txt` | plain-httpx replay past the end | 0 | `root[64]` is null |
| `search_state_austin_headless_limited.txt` | embedded state in headless Chrome: no review_count, 1-day hours, no photos | 5 | `root[64][i][1]` |
| `search_page_austin_python_ua_limited.txt` | replay with httpx default UA: no review_count, website as `/url?q=` redirect | 5 | `root[64][i][1]` |
| `search_page_austin_legacy_layout.txt` | replay with pruned pb (no block 34) | 5 | `root[0][1][1:][14]` (element 0 is a header) |

No place-page fixture: no place page was captured.

Trimming (all files): only the first <=5 business records are kept, and ad entries are dropped. The other outer elements are unchanged.
Removed from records: owner block (57) and owner photo (157), account-like numeric ids (181.6, 227.0.6), review snippet and reviews (142, 175),
photo-post metadata (37 reduced to the thumbnail URL at 37.0.0.6.0; 72 nulled), and any profile or contributor URL. Session ids were replaced at
capture time: page event id → `EI_<sha8>`, click tokens → `VED_REDACTED`, `psi`/`ech`/`sig` → `<redacted>`. No cookies were ever captured.

Key paths inside a record are listed in `spikes/findings.md` (field verification table). The decimal CID is not in search records:
derive it as `int(data_id.split(":")[1], 16)`.
