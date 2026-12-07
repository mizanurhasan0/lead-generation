# 03. Coverage and scoring

Scope: `backend/src/leadatlas/coverage/` (geocoding, adaptive grid, clipping, distance, plan estimate) and `backend/src/leadatlas/scoring/` (lead score). Both code against [01-contracts.md](01-contracts.md); section and field names below refer to it. Research background: [01-gosom-hannesegi](../research/01-gosom-hannesegi.md) §2, §3, fork notes; [02-scraper-kit](../research/02-scraper-kit-gmapsscraper.md) §2, §3, §7; [03-ghostmap](../research/03-ghostmap-contact-scraper.md) §4, §9. Clean room: everything here is our own design.

Items marked **(CCR-n)** were contract change requests (section C); all are resolved and in 01 (see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md)).

---

# Part A. `coverage`

## A0. File layout and exports

| File | Responsibility |
|---|---|
| `geo.py` | Constants, micro-degree helpers, `haversine_m`, bbox metrics (`height_km`, `width_km`, `area_km2`), `bbox_from_radius`, `cell_intersects_circle` |
| `cell_id.py` | `make_cell_id(bbox, zoom, depth) -> CellId` |
| `grid.py` | `QuadGridPlanner` (`initial_cells`, `split`, `can_split`), `zoom_for_side_km` |
| `estimate.py` | `build_estimate(...)`, warning codes; called by `QuadGridPlanner.estimate` |
| `area.py` | `distance_from_center_m`, `is_in_area` |
| `nominatim.py` | Request building, response parsing into an internal `NominatimHit`, pure `choose_hit(hits, country_code)` |
| `geocoder.py` | `NominatimGeocoder` (port `Geocoder`): dispatch on kind, cache, sanity limits, retries |
| `cache.py` | `InMemoryGeocodeCache` (tests, CLI without DB); implements `domain.ports.GeocodeCache` |
| `config.py` | `CoverageSettings` frozen dataclass, built in `bootstrap.py` from `domain.settings` (coverage never reads the environment) |
| `__init__.py` | Exports: `NominatimGeocoder`, `QuadGridPlanner`, `CoverageSettings`, `haversine_m`, `distance_from_center_m`, `is_in_area`, `make_cell_id`, `InMemoryGeocodeCache`, `EARTH_RADIUS_M` |

Every file stays under about 300 lines. Only `nominatim.py` and `geocoder.py` perform I/O; the rest is pure and synchronous.

Constants (in `geo.py`, not settings, because cell IDs and golden tests depend on them):

| Name | Value | Meaning |
|---|---|---|
| `EARTH_RADIUS_M` | `6_371_008.8` | IUGG mean radius |
| `KM_PER_DEG_LAT` | `111.32` | Kilometres per degree of latitude |
| `M_PER_DEG_SPHERE` | `EARTH_RADIUS_M * π / 180` (about 111 195 m) | Metres per degree of latitude on the sphere `haversine_m` uses |
| `RADIUS_BOX_MARGIN` | `1.005` | Outward margin of a radius box, so micro-degree snapping never cuts into the circle |
| `MICRO` | `1_000_000` | Micro-degrees per degree |
| `MAX_ABS_LAT` | `85.0` | Web-Mercator limit; areas beyond it are rejected |
| `ZOOM_MIN`, `ZOOM_MAX` | `10`, `18` | Zoom range the planner emits |

**Micro-degrees.** All cell edges are integers in micro-degrees (µ°, about 0.11 m): `u(x) = floor(x * 1_000_000 + 0.5)`, and back `x = u / 1_000_000`. Grid and split arithmetic is done on these integers, so tiling is exact and IDs never depend on float formatting.

Bbox metrics: `height_km = (max_lat - min_lat) * 111.32`; `width_km = (max_lng - min_lng) * 111.32 * max(cos(radians(mid_lat)), 0.01)` with `mid_lat = (min_lat + max_lat) / 2`; `area_km2 = height_km * width_km`.

## A1. Geocoder

```python
class NominatimGeocoder:                     # implements domain.ports.Geocoder
    def __init__(self, *, http: httpx.AsyncClient, limiter: RateLimiter, clock: Clock,
                 cache: GeocodeCache, settings: CoverageSettings) -> None: ...
    async def resolve(self, location: LocationSpec) -> GeoArea: ...
```

### A1.1 Behaviour per kind

| Kind | Steps | `GeoArea` result |
|---|---|---|
| `bbox` | No network. Apply limits (A1.5). | `name="bbox <min_lat>,<min_lng>,<max_lat>,<max_lng>"` (5 decimals), `center=bbox.center()`, `bbox` as given, `country_code=None`, `source="literal"` |
| `radius` | No network. On the haversine sphere, `M_PER_DEG_SPHERE = EARTH_RADIUS_M * π / 180` metres per degree: `dlat = radius_m / M_PER_DEG_SPHERE * 1.005`; `farthest_lat = min(abs(lat) + dlat, 90)` (the box edge farthest from the equator, where a degree of longitude is shortest); `dlng = radius_m / (M_PER_DEG_SPHERE * max(cos(radians(farthest_lat)), 0.01)) * 1.005`. The 0.5 % outward margin (`RADIUS_BOX_MARGIN`) is added before each edge is snapped to µ°. bbox = centre ± (`dlat`, `dlng`). Apply limits. | `name="radius <radius_m> m around <lat>,<lng>"`, `center` = the given centre, `radius_m` set **(CCR-1)**, `source="literal"` |
| `city` | Cache lookup, else Nominatim search (A1.2), choose (A1.3), build, apply limits, store in cache. | `name` = Nominatim `display_name` (max 200 chars), `center` = the hit's `lat`/`lon` if inside the bbox else `bbox.center()`, `bbox` from `boundingbox`, `country_code` = hit `address.country_code` upper-cased (else the requested code, else `None`), `source="nominatim"` or `"cache"` |

Radius example: centre (23.8103, 90.4125), 5 000 m gives bbox µ° `23765109, 90363088, 23855491, 90461912`.

The city centre is the settlement point reported by Nominatim (usually downtown), not the box centroid. Distance sorting and centre-first cell order are therefore relative to where businesses concentrate.

### A1.2 Nominatim request

`GET {nominatim_base_url}/search` with exactly these query parameters:

| Parameter | Value |
|---|---|
| `q` | City name, trimmed, inner whitespace collapsed (2..120 chars, else `InvalidInput`) |
| `format` | `jsonv2` |
| `limit` | `10` |
| `addressdetails` | `1` |
| `layer` | `address` (drops POIs server-side; selection below does not rely on it) |
| `accept-language` | `en` |
| `countrycodes` | lower-case `country_code`, only when given |

- Header `User-Agent: LeadAtlas/<version>`, plus ` (<nominatim_contact>)` when that setting is set. No browser-like user agent, no referer, no proxy. The contact is never sent unless the owner configured it.
- Before **every** attempt: `await limiter.acquire("nominatim")` (1 request per second, `nominatim_min_interval_s`). The geocoder never sleeps on its own for pacing.
- Timeout `nominatim_timeout_s` (10 s). Up to 3 attempts; waits of 2 s then 5 s through `Clock.sleep`. Retry on timeout, connection error, HTTP 429, HTTP 5xx. Do not retry other 4xx.
- Outcomes: HTTP 200 with an empty list, or no acceptable hit, raises `LocationNotFound("No place found for '<name>'[ in <CC>]")`. Exhausted retries, non-JSON body, or 4xx raise `GeocoderUnavailable` **(CCR-5)**. A network failure is never reported as "not found".

Fields read from each hit: `lat`, `lon`, `boundingbox` (`[south, north, west, east]` as strings), `addresstype`, `category`, `type`, `osm_type`, `importance`, `display_name`, `address.country_code`.

### A1.3 Choosing a hit (`choose_hit`, pure)

1. Drop hits with unparseable numbers, `south >= north`, or `west >= east` (the latter means the box crosses the antimeridian, which is unsupported).
2. If a country code was requested, drop hits whose `address.country_code` differs (defence in depth).
3. Assign a tier from `addresstype` (fall back to `type` when `addresstype` is missing; `category="boundary"`, `type="administrative"` with no `addresstype` counts as tier 1):

| Tier | `addresstype` values |
|---|---|
| 0 settlement | `city`, `town`, `village`, `municipality`, `borough`, `suburb`, `city_district`, `district`, `quarter`, `neighbourhood`, `hamlet` |
| 1 region | `county`, `state_district`, `state`, `province`, `region`, `island`, `archipelago`, `postcode` |
| 2 country | `country` |
| rejected | everything else (amenity, shop, building, highway, tourism and other POIs) |

4. Take the lowest non-empty tier. Within it sort by: `importance` descending (missing = 0), then `osm_type` in (`relation`, `way`) before `node` (real outline before a synthetic box), then original index. Take the first.
5. If only rejected hits exist, raise `LocationNotFound` with the hint "matches are points of interest; use a radius search around the address instead".
6. A city hit whose bbox has a side shorter than 1 km is expanded symmetrically around its centre to 1 km per side (`CITY_MIN_SIDE_KM = 1.0`).

There is no fallback to the next candidate when the chosen hit fails a sanity limit: the error names the chosen place so the user can refine the query.

### A1.4 Persistent cache (city lookups only)

- Port **(CCR-6)**: `GeocodeCache.get(key, max_age_s) -> GeoArea | None` and `put(key, area) -> None`, implemented by `storage` on the `geocode_cache` table defined in 05-storage §2.9 (key, name, source, centre, bbox, country code, `fetched_at`).
- Key: `"city|v1|" + norm(name) + "|" + (country_code or "")`, where `norm` = Unicode NFKC, `casefold()`, whitespace runs to one space, strip, no spaces around commas. Example: `city|v1|dhaka|BD`.
- TTL: `geocode_cache_ttl_s` = 15 552 000 (180 days). City outlines change rarely and the usage policy asks clients to cache.
- A hit returns the stored area with `source="cache"`. Only successful lookups are stored; "not found" is not cached, so a corrected spelling works immediately. Bump `v1` in the key when the selection rules change.
- Sanity limits are re-applied on a cache hit (settings may have changed).

### A1.5 Sanity limits

| Check | Kinds | Outcome |
|---|---|---|
| Any edge beyond ±85° latitude or ±180° longitude (a radius box can spill over) | all | `InvalidInput("area crosses the polar limit or the antimeridian")` |
| Either side shorter than 50 m | bbox | `InvalidInput("bbox is too small; use a radius search")` |
| `area_km2 > coverage_max_area_km2` (200 000) | all | `InvalidInput("'<name>' covers about <n> km², above the limit of 200 000 km². Search a city or region instead, or split it into several jobs.")` |
| `area_km2 > coverage_warn_area_km2` (10 000) | all | Accepted. `estimate` adds the `very_large_area` warning |

**Decision on country-sized results: reject, no confirmation flag.** Size is judged by area only, not by `addresstype`, so city-states (Singapore) work while France or Texas are refused with a clear message. A flag would need a `JobSpec` change and such a job would exhaust `max_cells` before covering anything properly. The limit sits just above the largest contract-valid radius box (200 km radius = 160 000 km²).

## A2. Grid planning

```python
class QuadGridPlanner:                       # implements domain.ports.GridPlanner; pure
    def __init__(self, settings: CoverageSettings, has_proxies: Callable[[], bool]) -> None: ...
    def initial_cells(self, area: GeoArea, options: GridOptions) -> tuple[Cell, ...]: ...
    def split(self, cell: Cell) -> tuple[Cell, ...]: ...
    def can_split(self, cell: Cell, options: GridOptions) -> bool: ...        # CCR-3
    def estimate(self, area: GeoArea, spec: JobSpec) -> PlanEstimate: ...
```

`has_proxies` is supplied by `bootstrap.py` and only feeds a warning. No method uses time, randomness, or I/O; equal inputs give equal outputs.

### A2.1 `initial_cells` algorithm

1. `H = height_km(area.bbox)`, `W = width_km(area.bbox)`.
2. Cell size: `cell_km = options.initial_cell_km` when set (valid range 0.2..50, see CCR-8); otherwise `cell_km = clamp(max(H, W) / coverage_target_cells_per_side, coverage_cell_km_min, coverage_cell_km_max)` = `clamp(max(H, W) / 3, 0.5, 20.0)`. A typical city (10 to 60 km across) therefore starts as about 3 × 3.
3. `rows = max(1, ceil(H / cell_km - 1e-9))`, `cols = max(1, ceil(W / cell_km - 1e-9))`. Counts are rounded up and the box is divided evenly, so cells are at most the requested size.
4. Edges in µ°: `lat_edge[i] = u_min_lat + (i * (u_max_lat - u_min_lat)) // rows` for `i = 0..rows` (same for longitude with `cols`). Cell `(r, c)` spans `lat_edge[r]..lat_edge[r+1]` and `lng_edge[c]..lng_edge[c+1]`; row 0 is the southernmost, column 0 the westernmost. Neighbours share the same integer edge, and the outer edges equal the area bbox snapped to µ°. Cells do not overlap and have no margin.
5. Radius areas only (A5): drop cells that do not intersect the circle.
6. If the remaining count exceeds `options.max_cells`: `cell_km *= max(1.05, sqrt(count / max_cells))` and repeat from step 3 (at most 64 rounds; the loop always ends because one cell is reachable).
7. All cells of the grid get `zoom = zoom_for_side_km(max(cell_height_km, cell_width_km))` measured on cell `(0, 0)` of the full grid (before the radius drop), `depth = 0`, `parent_id = None`, `center = bbox.center()`, `id = make_cell_id(...)`.
8. Order by the key `(round(haversine_m(cell.center, area.center)), row, col)`: nearest to the area centre first, ties by row then column. Early results are the central ones and a job cut short by `MAX_DURATION` has covered the core.

Example (bbox 23.70, 90.33, 23.90, 90.51; no `initial_cell_km`): `H = 22.264`, `W = 18.334`, `cell_km = 7.421`, `rows = cols = 3`, latitude edges µ° `23700000, 23766666, 23833333, 23900000`, longitude edges `90330000, 90390000, 90450000, 90510000`, zoom 13, order `(1,1), (1,0), (1,2), (0,1), (2,1), (2,0), (2,2), (0,0), (0,2)`.

### A2.2 Zoom from cell size

`zoom_for_side_km(side)` uses the longer cell side. The bands are powers of two around "5 km = zoom 14", chosen so an 800 px wide map view is slightly wider than the cell (zoom 14 shows about 7.6 km at the equator and 5.4 km at 45° latitude).

| Longer side (km) | > 40 | (20, 40] | (10, 20] | (5, 10] | (2.5, 5] | (1.25, 2.5] | (0.625, 1.25] | (0.3125, 0.625] | ≤ 0.3125 |
|---|---|---|---|---|---|---|---|---|---|
| Zoom | 10 | 11 | 12 | 13 | 14 | 15 | 16 | 17 | 18 |

Implement as an ordered threshold list with `<=` comparisons (no `log2`). Halving a cell moves it exactly one band, which matches the `zoom + 1` rule of `split`.

## A3. Cell IDs

```
canonical = "v1|{u_min_lat}|{u_min_lng}|{u_max_lat}|{u_max_lng}|{zoom}|{depth}"   # integers, base 10, "-" for negatives
CellId    = sha256(canonical.encode("ascii")).hexdigest()[:20]                     # 20 lower-case hex chars = 80 bits
```

- Inputs are the bbox edges in µ° (`u(x)` from A0), the zoom, and the depth. Nothing else: no keyword, job id, parent id, row, or timestamp. The storage key for a cell is `(job_id, keyword, cell_id)`.
- The same area and options always yield the same IDs, on any machine and after a restart, which is what resume relies on. A bbox read back from PostgreSQL (`double precision`) maps to the same integers because `u` rounds to the nearest µ°.
- Golden vectors (must pass byte for byte):

```
v1|23700000|90330000|23900000|90510000|12|0      -> 9fad258a3eab19a66b76
v1|23700000|90330000|23766666|90390000|13|0      -> c88b83246a27ed34f259
v1|23766666|90390000|23833333|90450000|13|0      -> 93f7fe74d830d0be5bbe
v1|23700000|90330000|23733333|90360000|14|1      -> 5c8f207270caef185939
v1|-33900000|-70750000|-33300000|-70500000|12|0  -> 8a174c58677613696279
```

## A4. Adaptive split

`split(cell)` is pure geometry and total:

1. `mid_lat = (u_min_lat + u_max_lat) // 2`, `mid_lng = (u_min_lng + u_max_lng) // 2` (integer floor division).
2. Return exactly four children in the fixed order **SW, SE, NW, NE**, each with `zoom = min(cell.zoom + 1, ZOOM_MAX)`, `depth = cell.depth + 1`, `parent_id = cell.id`, `center = bbox.center()`, and its own `make_cell_id`.
3. The children share the midlines and the parent's outer edges, so they cover the parent exactly with no overlap.
4. If a midline equals an edge (cell narrower than 2 µ°) raise `InvalidInput`; this is a broken invariant that cannot occur when `can_split` is honoured.

Example: the SW child of cell `c88b83246a27ed34f259` above is `v1|23700000|90330000|23733333|90360000|14|1` = `5c8f207270caef185939`; SE `84c6706c7ce711cf5ceb`, NW `819bf2fcb28abbf423cd`, NE `577fbc8fdb594246e365`.

`can_split(cell, options)` **(CCR-3)** is the planner's policy: `cell.depth < options.max_depth` **and** `min(cell_height_m, cell_width_m) >= 2 * coverage_min_cell_m`. The floor is **200 m** per child side: below that a map view shows a single block and Google returns the surrounding neighbourhood regardless of the viewport, so further splitting only repeats results. The zoom cap of 18 does not block a split by itself.

**When the orchestrator splits** (01-contracts §6, step 2): `result.block is None` and `result.saturated` and `planner.can_split(cell, job.spec.grid)` and the cell budget allows. The budget assumed here (06-jobs is normative): per `(job, keyword)`, cells ever created (initial + all children, including `SPLIT` parents) must stay ≤ `max_cells`, so a split needs `created + 4 <= max_cells`. The planner never looks at result counts; `saturated` comes from the collector.

**Saturated but not split.** The cell is marked `DONE` (its places are kept) and a truncation reason is recorded **(CCR-4)**, first match wins: `max_depth` (depth limit), `min_cell_size` (floor), `max_cells` (budget). The job may still end `COMPLETED`, but `Progress.cells_truncated` is greater than zero and the UI states that coverage in those cells is capped at Google's per-search limit (about 120 to 145 results, spike S1). This must never be silent.

## A5. Radius locations and `in_area`

Cell versus circle (`cell_intersects_circle`): take the point of the cell nearest to the centre, `p = (clamp(center.lat, min_lat, max_lat), clamp(center.lng, min_lng, max_lng))`, and keep the cell when `haversine_m(center, p) <= radius_m * 1.005 + 1`. The small tolerance makes the test conservative (keep rather than drop). The cell containing the centre is always kept. Cells are **not** trimmed to the circle; they stay rectangles.

```python
def distance_from_center_m(area: GeoArea, point: GeoPoint | None) -> float | None     # CCR-2
def is_in_area(area: GeoArea, point: GeoPoint | None, *, strict_clip: bool) -> bool   # CCR-2
```

| Case | `distance_m` | `in_area` |
|---|---|---|
| `point is None` (place without coordinates) | `None` | `True` (cannot be proven outside; a lead is never dropped for missing data) |
| `strict_clip` is `False` | `haversine_m(area.center, point)` | `True` |
| Radius job (`area.radius_m` set) | same | `distance_m <= area.radius_m` (inclusive) |
| City or bbox job | same | `area.bbox.contains(point)` (inclusive edges, the **area** box, not the cell box) |

Results are clipped against the area, never against the cell that found them: Google does not respect the viewport, so a cell legitimately returns places from its neighbours, and dedup makes them one business.

## A6. `haversine_m`

```
φ1, λ1, φ2, λ2 = radians(a.lat), radians(a.lng), radians(b.lat), radians(b.lng)
h = sin²((φ2 − φ1) / 2) + cos φ1 · cos φ2 · sin²((λ2 − λ1) / 2)
d = 2 · EARTH_RADIUS_M · asin(min(1, sqrt(h)))
```

- Returns metres as `float`, never negative, symmetric, `0.0` for identical points. The `min(1, …)` guards antipodal rounding.
- Precision: the implementation must match the vectors below within **0.5 m**. Against the real ellipsoid the spherical model is off by up to about 0.5 % (about 5 m per km worst case), which is accepted for nearest-first sorting and radius clipping. Do not use it where sub-metre truth matters.

| # | Point A (lat, lng) | Point B (lat, lng) | Expected (m) |
|---|---|---|---|
| 1 | 23.8103, 90.4125 | 23.8103, 90.4125 | 0.0 |
| 2 | 0, 0 | 0, 1 | 111 195.08 |
| 3 | 0, 0 | 90, 0 | 10 007 557.22 |
| 4 | 23.8103, 90.4125 (Dhaka) | 22.3569, 91.7832 (Chattogram) | 213 952.49 |
| 5 | 51.5074, −0.1278 (London) | 48.8566, 2.3522 (Paris) | 343 556.54 |
| 6 | 0, 179.5 | 0, −179.5 | 111 195.08 (antimeridian wrap) |
| 7 | 23.8103, 90.4125 | 23.8113, 90.4125 | 111.20 |

## A7. Estimate

`estimate(area, spec)` runs `initial_cells(area, spec.grid)` and applies the formulas below. Constants are settings (section C) so Phase 0 measurements can replace them without code changes.

| Setting | Low | High | Source |
|---|---|---|---|
| `est_search_s_fast` | 3.0 | 18.0 | 1 page vs about 6 pages at about 1 s fetch + 2 s `google_search_min_interval_s` (a saturated search reaches 120–145 results in 6–8 pages, spike S1; `fast_max_pages` 10 is only a hard cap); research 01 §10 measured 5.2 s unthrottled for about 3 pages |
| `est_search_s_browser` | 12.0 | 36.0 | Research 02 §2 and §7: "about 25 s per tile per keyword"; measured 21.8 s (87 s / 4 tiles) and 35.7 s (321 s / 9 tiles) |
| `est_places_per_search` | 15 | 60 | Research 02 §7: 52 and 56 unique places per tile in city grids; sparse fringe cells far fewer |
| `est_detail_fraction` | 0.2 | 0.7 | Share of places needing a detail call in `HYBRID` (initial guess) |
| `est_detail_s_per_place` | 0.5 | 0.5 | About 1.2 s per call at `google_detail_concurrency` = 3 |
| `est_split_factor_high` | — | 3.0 | Research 02 §2: adaptive splitting costs "up to 5×" tiles; 3× is the planning figure |
| `est_site_fraction` | 0.6 | 0.6 | Share of places with a crawlable own site |
| `est_site_s` | homepage 2, key_pages 6, deep 15 | same | Seconds per site before dividing by `site_concurrency` |

```
K = len(spec.keywords);  C = len(initial cells);  searches = C * K
searches_hi = min(ceil(C * est_split_factor_high), max(C, spec.grid.max_cells)) * K
S = est_search_s_fast if collect_mode in (FAST, HYBRID) else est_search_s_browser
places_lo = searches * est_places_per_search.low;  places_hi = searches_hi * est_places_per_search.high   # each capped by spec.max_results when set
collect_lo = searches * S.low;            collect_hi = searches_hi * S.high
detail_x   = places_x * est_detail_fraction.x * est_detail_s_per_place     # HYBRID only, else 0
enrich_x   = places_x * est_site_fraction * est_site_s[enrich_mode] / site_concurrency   # 0 when enrich_mode = OFF
est_duration_s_low  = ceil(collect_lo + detail_lo + enrich_lo)
est_duration_s_high = ceil(collect_hi + detail_hi + enrich_hi)
```

`PlanEstimate.cells = C`, `PlanEstimate.searches = searches` (before any split, as the contract says). The high figure is a planning number, not a bound.

Worked example (9 cells, 1 keyword, `HYBRID`, `KEY_PAGES`, `site_concurrency` 16): low = 27 + 13.5 + 30.375 = **71 s**; high = 27 searches: 486 + 567 + 364.5 = **1 418 s**. Same grid, `FAST` with `enrich_mode = OFF`: **27 s .. 486 s**. For comparison, research 02 §7 measured 321 s for a 9-tile browser grid without crawling.

Warnings are strings of the form `"<code>: <message>"`; the code is stable and the UI may key on it. Order as listed.

| Code | Condition | Message gist |
|---|---|---|
| `very_large_area` | `area_km2 > coverage_warn_area_km2` | Area is about n km²; initial cells are x km wide, dense zones depend on splitting |
| `cell_cap_hit` | Step 6 of A2.1 enlarged the cells | Cells grew from a km to b km to fit `max_cells`; raise `max_cells` or shrink the area |
| `no_split_headroom` | `C > max_cells / 2` | Little budget is left for adaptive splitting; saturated cells may be truncated |
| `large_job_no_proxies` | `searches_hi >= warn_searches_without_proxy` (50) and `has_proxies()` is false | n to m searches from one IP; a block is likely, consider proxies or fewer keywords |
| `may_exceed_max_duration` | `est_duration_s_high > spec.max_duration_s` | The job may stop as partial (max_duration) before finishing |

## A8. Empty cell versus block (the planner's view)

- A search that returns zero places with `block is None` is a normal outcome: sea, parks, industrial zones, and the corners of a city box are often empty. The cell is `DONE` with `found = 0`.
- Empty is not saturation: the planner splits only on `CollectResult.saturated`, never on a count, and never on an empty or short result (research 03 §9: "empty sea cells mistaken for saturation").
- Empty is not failure: an empty cell does not count toward `block_max_cells_before_stop`, does not touch the breaker, and is not retried. Only a `BlockSignal` does those things. Deciding that an empty page is really a block (`EMPTY_ANOMALY`) is the collector's job, based on page markers, and is specified in 02-maps.
- Centre-first ordering means the fringe (where empties cluster) is searched last, so a run of empty cells late in a job is expected and must not trigger "sudden drop" heuristics.
- A cell that was abandoned (blocked, cancelled, deadline) is never reported as done (research 03 §9: "abandoned grid cells counted as completed"); that is enforced by the cell status, not by the planner.
- The estimate's low figure already assumes sparse cells (15 places per search).

## A9. Test plan (coverage)

Unit tests live in `backend/tests/unit/coverage/`. Property tests use Hypothesis, as listed in 11-quality.

| Test | Proves |
|---|---|
| `test_haversine_vectors` | The seven vectors in A6 within 0.5 m |
| `test_haversine_properties` (property) | Symmetry, non-negativity, zero on identical points, triangle inequality within 1e-6 relative |
| `test_radius_bbox_contains_circle` (property) | Points at distance ≤ radius along 16 bearings lie inside the bbox built in A1.1 |
| `test_initial_grid_tiles_bbox` (property) | Sum of cell areas in µ° equals the bbox area; every cell edge is shared with a neighbour or the outer edge; no two cells overlap |
| `test_initial_grid_example` | The A2.1 example: 9 cells, exact µ° edges, zoom 13, exact order |
| `test_derived_cell_size_bounds` | A 2 km area gives `cell_km` 0.667 (3 × 3); a 1 km area clamps to 0.5 (2 × 2); a 300 km area clamps to 20 km (15 × 15); a 300 m bbox gives a single cell |
| `test_max_cells_clamp` (property) | `len(cells) <= max_cells` for any area and option; clamp reported through `cell_cap_hit` |
| `test_order_nearest_first` (property) | Distances to the centre are non-decreasing; equal inputs give an identical tuple |
| `test_zoom_table` | Each band edge in A2.2, both sides of every threshold |
| `test_cell_id_vectors` | The five vectors in A3 |
| `test_cell_id_stable` (property) | Same bbox after a float round trip (`u / 1e6` then `u()`) gives the same ID; different zoom or depth gives a different ID |
| `test_split_covers_parent` (property) | Exactly 4 children; union equals parent; pairwise disjoint; order SW, SE, NW, NE; `zoom = min(z + 1, 18)`; `depth + 1`; `parent_id` set |
| `test_split_matches_zoom_table` (property) | For any initial cell below the cap, child zoom equals `zoom_for_side_km(child side)` |
| `test_split_ids_deterministic` | Splitting twice gives identical IDs; the A4 example IDs |
| `test_can_split_rules` | False at `max_depth`; false when the shorter side is under 400 m; true otherwise |
| `test_radius_drops_outside_cells` | For a 10 km radius with 1 km cells, corner cells are absent, the centre cell is present, and every kept cell passes `cell_intersects_circle` |
| `test_is_in_area_table` | Every row of the A5 table, including the inclusive boundary |
| `test_estimate_example` | The A7 worked numbers (71, 1 418, 27, 486) |
| `test_estimate_warnings` | Each warning code fires on its condition and only then |
| `test_choose_hit_tiers` | Settlement beats region beats country; POI-only raises `LocationNotFound`; country filter; relation beats node on equal importance |
| `test_nominatim_request_shape` | Exact parameters and `User-Agent`; `limiter.acquire("nominatim")` is called once per attempt (fake limiter, `httpx.MockTransport`) |
| `test_nominatim_retry_and_errors` | 503 then 200 succeeds after one fake-clock wait of 2 s; three timeouts raise `GeocoderUnavailable`; empty list raises `LocationNotFound`; 403 is not retried |
| `test_geocode_cache` | Second resolve makes no HTTP call and returns `source="cache"`; expired entry refetches; key normalisation ("  Dhaka ,BD " equals "dhaka,bd") |
| `test_sanity_limits` | Area over the limit, polar spill, and tiny bbox raise `InvalidInput` with the documented messages; 200 km radius is accepted |

No test contacts the real Nominatim service.

## A10. Acceptance criteria (coverage)

- [ ] `mypy --strict`, ruff, and import-linter pass; `coverage` imports only `domain`, the standard library, and `httpx`.
- [ ] All tests in A9 pass; line coverage of the pure files is at least 95 %.
- [ ] `initial_cells`, `split`, `can_split`, `estimate`, `haversine_m`, `is_in_area` perform no I/O and call no clock or random source.
- [ ] Planning 400 cells takes under 50 ms; `split` under 1 ms.
- [ ] Golden vectors in A3, A4, A6 match exactly.
- [ ] One Nominatim request per second at most, proven with the fake limiter and clock; identifying `User-Agent` present on every request.
- [ ] A city resolved twice within the TTL causes one HTTP request in total.
- [ ] Every error path produces the documented exception type and a message a non-technical user can act on.

## A11. Pitfalls to design against (coverage)

1. **Float edges.** Computing edges as `min + i * step` in floats leaves gaps or overlaps and unstable IDs. Use the integer µ° formulas only.
2. **Longitude scaling.** Forgetting `cos(latitude)` makes cells at 60° twice as wide in degrees as intended. Clamp the cosine at 0.01.
3. **Zoom is a hint.** Google returns places outside the viewport; clipping is by area in `is_in_area`, never by cell.
4. **Saturation on raw counts.** A cell can be saturated mostly by out-of-area places. Split anyway; do not "correct" the flag with in-area counts.
5. **Empty is normal** (A8). Never split, retry, or alarm on an empty cell.
6. **Silent truncation.** A saturated cell that cannot split must be recorded (CCR-4).
7. **Budget starvation.** An initial grid near `max_cells` leaves nothing for splits; warn (`no_split_headroom`) and keep the derived grid small (3 × 3).
8. **Changing options between runs.** Cell IDs depend on the area and grid options. Resume must reuse the persisted cells, not re-plan; re-planning is only for a new job.
9. **Nominatim centroid versus settlement point.** Use the hit's `lat`/`lon`, and prefer real outlines over synthetic node boxes.
10. **Not found versus unavailable.** A timeout must not become `LocationNotFound`.
11. **Antimeridian and poles.** Rejected explicitly instead of producing an inverted box.
12. **Hidden pacing.** No `asyncio.sleep` or wall clock in the geocoder; only the injected limiter and clock.

---

# Part B. `scoring`

## B0. File layout and exports

| File | Responsibility |
|---|---|
| `facts.py` | `LeadFacts`: a frozen dataclass derived once from `LeadView` (usable emails, social count, tech, crawl state). No scoring logic |
| `signals.py` | The signal catalogue: ordered tuple of `Signal(name, kind, compute)`; `compute(facts) -> SignalValue(permille, reason)` |
| `profiles.py` | `BUILTIN_PROFILES`, `validate_profile` (the `ScoreProfile` model is `domain.models.ScoreProfile`) |
| `scorer.py` | `WeightedScorer` (port `Scorer`) |
| `__init__.py` | Exports: `WeightedScorer`, `BUILTIN_PROFILES`, `SIGNAL_NAMES`, `validate_profile` |

```python
class WeightedScorer:                        # implements domain.ports.Scorer; pure
    def __init__(self, profiles: Mapping[str, ScoreProfile] = BUILTIN_PROFILES) -> None: ...
    def with_custom(self, profiles: Sequence[ScoreProfile]) -> "WeightedScorer": ...  # port method; validates, returns a new instance
    def profile_names(self) -> tuple[str, ...]: ...                                  # CCR-7
    def score(self, lead: LeadView, profile: str) -> LeadScore: ...                  # unknown profile -> InvalidInput
```

The scorer reads only its `LeadView` argument. It ignores `lead.score`, `distance_m`, and `in_area`: distance is a sort key, not a quality signal, and 05-storage §2.8 stores one score per business and profile, so scores must not depend on the job. No network, clock, randomness, or settings lookups.

## B1. Arithmetic

- Every signal yields an integer **value `v` in permille, 0..1000**, and a reason string. Unknown data (not crawled, check failed, `None`) yields 0 with a reason that says so; it is never treated as a negative fact.
- A profile gives each signal an integer **weight `w`**. Positive signals have `w` in 0..100; penalties have `w` in −100..0. The positive weights of a profile sum to exactly **100**.
- Points per signal, integer arithmetic, round half up: `points = (w * v + 500) // 1000` for `w > 0`; `points = -((-w * v + 500) // 1000)` for `w < 0`.
- `raw = sum(points)`. `total = clamp(raw, 0, 100)`. Because the positive weights sum to 100, `raw` never exceeds 100; only the floor can clamp.
- `ScorePart` entries, in catalogue order (B2): one per positive signal with `w > 0` (even when it earned 0 points, so the UI can show what is missing); one per penalty that fired (`points < 0`). If `raw < 0`, a final part `ScorePart(name="floor", points=-raw, reason="Score cannot go below 0")` is appended.
- Invariant: `sum(part.points for part in parts) == total`, always.
- `LeadScore(total, profile=<profile name>, parts)`. The UI obtains each part's maximum from the profile weights (`GET /settings/scoring`), so reasons carry facts only.

## B2. Signal catalogue

Derived facts (`facts.py`), with `W = lead.website`:

- `crawl_ok` = `W` is set, `W.fetch_status` in (`HTTP`, `RENDERED`), and not `W.mismatch`.
- `emails` = `W.contacts` of kind `EMAIL` (empty when `W` is `None`). `usable` = emails with neither `MX_FAIL` nor `DISPOSABLE`.
- `social_count` = distinct `platform` among `W.contacts` of kind `SOCIAL`; if that is 0 and `lead.website_kind == SOCIAL_ONLY`, it is 1 (the listing itself points at a social page).
- `tech` = `W.tech` when `crawl_ok`, else `None`. `pixels` = `tech.pixels` or empty. `paid` = `pixels ∩ {META, GOOGLE_ADS, BING_ADS, LINKEDIN_INSIGHT, TIKTOK}`.
- `listing_phone` = `lead.phone` when it is set and `is_valid`, else `None`.

Positive signals (order is normative):

| # | Name | Value `v` (permille) | Reason text |
|---|---|---|---|
| 1 | `email_deliverable` | 1000 any usable email has `MX_OK`; 500 usable emails exist, none `MX_OK`; else 0 | "Email with a working mail domain" / "Email found, mail domain not verified" / "No usable email" |
| 2 | `email_own_domain` | 1000 any usable email has `OWN_DOMAIN`; else 0 | "Email on the business's own domain" / "No own-domain email" |
| 3 | `email_personal` | 1000 any usable email lacks `ROLE`; 500 usable emails exist, all `ROLE`; else 0 | "Named mailbox" / "Role mailbox only" / "No usable email" |
| 4 | `phone` | By `listing_phone.line_type`: `MOBILE` 1000; `FIXED_OR_MOBILE` 800; `VOIP` 600; `FIXED_LINE`, `TOLL_FREE`, `UAN` 500; any other type 300. No listing phone: 300 if `W` has a `PHONE` contact, else 0 | "Mobile number" / "Fixed-or-mobile number" / "VoIP number" / "Landline or service number" / "Phone with unknown line type" / "No phone" |
| 5 | `social` | `social_count` ≥ 2: 1000; 1: 700; 0: 0 | "{n} social profiles" / "1 social profile" / "No social profile" |
| 6 | `rating` | `r10 = floor(rating * 10 + 0.5)`; `v = clamp((2000 * (r10 − 30) + 15) // 30, 0, 1000)`; `None` gives 0. Linear from 3.0 (0) to 4.5 (1000) | "Rating {rating:.1f}" / "No rating" |
| 7 | `reviews` | `v = min(1000, floor(1000 * log10(1 + n) / log10(501) + 0.5))`; `None` gives 0. Full marks at 500 reviews | "{n} reviews" / "No review count" |
| 8 | `has_site` | `website_kind == SITE`: 1000 if `crawl_ok`; 0 if `W` is set and `W.fetch_status == DNS_ERROR`; otherwise 500 (not crawled, crawl failed, or mismatch). Other kinds 0 | "Website reachable" / "Website domain does not resolve" / "Website listed, not confirmed" / "No own website" |
| 9 | `https` | 1000 if `tech.https is True`, else 0 | "HTTPS enabled" / "No HTTPS or not checked" |
| 10 | `mobile_friendly` | 1000 if `tech.mobile_friendly is True`, else 0 | "Mobile friendly" / "Not mobile friendly or not checked" |
| 11 | `cms` | 1000 for `WORDPRESS`, `SHOPIFY`, `WIX`, `SQUARESPACE`, `WEBFLOW`; 500 for `OTHER`; else 0 | "Built on {cms}" / "Other CMS" / "CMS not detected" |
| 12 | `ad_pixels` | `len(paid)`: 0 → 0; 1 → 700; 2 → 900; ≥ 3 → 1000 | "Ad pixels: {names sorted, comma-separated}" / "No ad pixels detected" |
| 13 | `analytics` | 1000 if `GOOGLE_ANALYTICS` in `pixels`, else 0 | "Analytics installed" / "No analytics detected" |
| 14 | `website_gap` | First match: kind `NONE` or `INVALID` 1000; `SITE` with `W` set and `DNS_ERROR` 900; `SOCIAL_ONLY` or `DIRECTORY` 800; `SITE` with `W.mismatch` 600; `SITE`, `crawl_ok`, `tech` set: 250 × [`https is False`] + 250 × [`mobile_friendly is False`]; else 0 | "No website on the listing" / "Website domain does not resolve" / "Only a social or directory page" / "Listed website belongs to someone else" / "Site lacks HTTPS and mobile layout" / "Site lacks HTTPS" / "Site lacks a mobile layout" / "Working website" / "Website not checked" |
| 15 | `completeness` | 200 × count of non-null among `place.phone_raw`, `place.address.full`, `place.primary_category`, `place.hours` (non-empty), `place.location` | "{k} of 5 listing fields present" |

Penalty signals:

| # | Name | Value `v` | Reason text |
|---|---|---|---|
| 16 | `website_mismatch` | 1000 if `W` is set and `W.mismatch`, else 0 | "Listed website does not match the business" |
| 17 | `email_undeliverable` | 1000 if `emails` is non-empty and `usable` is empty, else 0 | "All emails fail the mail-domain check" |
| 18 | `closed` | `place.status_text` case-folded contains "permanently closed": 1000; contains "temporarily closed": 300; else 0 (English only; the collector always uses `hl=en`) | "Permanently closed" / "Temporarily closed" |

Review curve reference values: 0 → 0, 1 → 111, 10 → 386, 12 → 413, 45 → 616, 100 → 742, 180 → 836, 320 → 928, 500+ → 1000. Rating: 3.5 → 333, 3.9 → 600, 4.0 → 667, 4.4 → 933, 4.5+ → 1000. Both are non-decreasing.

## B3. Profiles

**Decision: profiles are data, not code.** Built-in profiles are frozen `ScoreProfile` objects declared as Python literals in `profiles.py` (type-checked, no YAML dependency). Custom profiles are the same model as JSON, stored through `ScoreProfileRepo` (`PUT /settings/scoring`) and loaded by `jobs` through the port method `Scorer.with_custom(...)` before the scoring stage.

```python
class ScoreProfile:              # domain.models; field limits validated there, rules 2-5 below by scoring
    name: str                    # ^[a-z][a-z0-9_]{1,31}$
    label: str                   # 1..60 chars, shown in the UI
    description: str = ""        # up to 300 chars
    weights: Mapping[str, int]   # signal name -> weight; a missing signal has weight 0
```

Built-in weight tables (blank = 0):

| Signal | `default` | `needs_website` | `runs_ads` | `contactable` |
|---|---|---|---|---|
| `email_deliverable` | 22 | | 15 | 35 |
| `email_own_domain` | 8 | | | 10 |
| `email_personal` | 5 | | | 10 |
| `phone` | 15 | 20 | 5 | 35 |
| `social` | 5 | 5 | | 5 |
| `rating` | 10 | 10 | 5 | |
| `reviews` | 10 | 20 | 10 | |
| `has_site` | 8 | | 5 | |
| `https` | 3 | | | |
| `mobile_friendly` | 3 | | | |
| `cms` | | | 5 | |
| `ad_pixels` | 4 | | 45 | |
| `analytics` | 2 | | 10 | |
| `website_gap` | | 40 | | |
| `completeness` | 5 | 5 | | 5 |
| **Positive sum** | **100** | **100** | **100** | **100** |
| `website_mismatch` | −15 | | −30 | −20 |
| `email_undeliverable` | −10 | | −5 | −15 |
| `closed` | −100 | −100 | −100 | −100 |

Intent: `default` is a balanced, contactable, reputable business. `needs_website` favours no site, a social-only page, or an outdated site, combined with many reviews and a phone to call (a wrong website is an opportunity there, so no mismatch penalty). `runs_ads` is dominated by installed ad pixels, as in research 02 §3 ("pixels dominate; reviews, rating and having an email add a little"); pixels show installed tags, not live campaigns. `contactable` is a verified email plus a mobile number. A permanently closed business scores 0 in every profile.

Validation of a custom profile (`validate_profile`, raises `InvalidInput` listing every violation):

1. `name` matches the pattern and is not a built-in name. Built-ins cannot be edited or deleted; copy one under a new name to tune it.
2. Every key of `weights` is in the catalogue (B2). The message lists the valid names.
3. Every weight is an integer. Positive signals: 0..100. Penalty signals: −100..0.
4. The positive weights sum to exactly 100; the message reports the actual sum.
5. `label` and `description` respect their lengths. At most 20 custom profiles.

`JobSpec.score_profile` must name an existing profile at job creation (`api`/`jobs` check `profile_names()`); `score()` raises `InvalidInput` for an unknown name.

## B4. Worked examples (golden tests)

Each lead is a fixture in `backend/tests/unit/scoring/golden.py`. Only the fields that matter are listed; everything else is `None` or empty.

| Lead | Listing | Website and contacts |
|---|---|---|
| **A** full presence | rating 4.6, 180 reviews, phone `MOBILE` valid, all 5 completeness fields, status "Open ⋅ Closes 9 PM" | kind `SITE`, fetch `HTTP`, no mismatch. Emails: `info@…` {`OWN_DOMAIN`, `ROLE`, `MX_OK`} and `dr.rahman@…` {`OWN_DOMAIN`, `MX_OK`}. Socials: Facebook, Instagram. Tech: `WORDPRESS`, https, mobile friendly, pixels {`META`, `GOOGLE_ADS`, `GOOGLE_ANALYTICS`} |
| **B** no website | rating 4.4, 320 reviews, phone `FIXED_LINE` valid, all 5 fields | kind `NONE`, `website = None` |
| **C** social only | rating 3.9, 45 reviews, phone `MOBILE` valid, 4 of 5 fields (`hours` missing) | kind `SOCIAL_ONLY`, `website = None` |
| **D** stale site | rating 4.8, 12 reviews, phone `VOIP` valid, 4 of 5 fields, no status | kind `SITE`, fetch `HTTP`, no mismatch. One email {`FREE_MAIL`, `MX_FAIL`}. No socials. Tech: no CMS, `https = False`, `mobile_friendly = False`, pixels {`META`} |

Signal values:

| Lead | deliv. | own | pers. | phone | social | rating | reviews | has_site | https | mobile | cms | ad_px | analyt. | gap | compl. | penalties |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 1000 | 1000 | 1000 | 1000 | 1000 | 1000 | 836 | 1000 | 1000 | 1000 | 1000 | 900 | 1000 | 0 | 1000 | none |
| B | 0 | 0 | 0 | 500 | 0 | 933 | 928 | 0 | 0 | 0 | 0 | 0 | 0 | 1000 | 1000 | none |
| C | 0 | 0 | 0 | 1000 | 700 | 600 | 616 | 0 | 0 | 0 | 0 | 0 | 0 | 800 | 800 | none |
| D | 0 | 0 | 0 | 600 | 0 | 1000 | 413 | 1000 | 0 | 0 | 0 | 700 | 0 | 500 | 800 | `email_undeliverable` 1000 |

Points (signals with 0 points omitted from the sums below, but present in `parts` when their weight is positive):

| Lead | Profile | Arithmetic (points) | Total |
|---|---|---|---|
| A | `default` | 22 + 8 + 5 + 15 (phone) + 5 (social) + 10 (rating) + 8 (reviews 10×836) + 8 (site) + 3 + 3 + 4 (ad 4×900 = 3.6) + 2 + 5 | **98** |
| A | `needs_website` | 20 (phone) + 5 (social) + 10 (rating) + 17 (reviews 20×836 = 16.72) + 0 (gap) + 5 | **57** |
| A | `runs_ads` | 15 (email) + 5 (phone) + 5 (rating) + 8 (reviews) + 5 (site) + 5 (cms) + 41 (ad 45×900 = 40.5) + 10 | **94** |
| A | `contactable` | 35 + 10 + 10 + 35 + 5 + 5 | **100** |
| B | `default` | 8 (phone 15×500 = 7.5) + 9 (rating 9.33) + 9 (reviews 9.28) + 5 | **31** |
| B | `needs_website` | 10 (phone) + 9 (rating) + 19 (reviews 20×928 = 18.56) + 40 (gap) + 5 | **83** |
| B | `runs_ads` | 3 (phone 2.5) + 5 (rating 4.67) + 9 (reviews) | **17** |
| B | `contactable` | 18 (phone 35×500 = 17.5) + 5 | **23** |
| C | `default` | 15 (phone) + 4 (social 3.5) + 6 (rating) + 6 (reviews 6.16) + 4 (compl.) | **35** |
| C | `needs_website` | 20 (phone) + 4 (social) + 6 (rating) + 12 (reviews 12.32) + 32 (gap 40×800) + 4 | **78** |
| C | `runs_ads` | 5 (phone) + 3 (rating) + 6 (reviews) | **14** |
| C | `contactable` | 35 (phone) + 4 (social) + 4 (compl.) | **43** |
| D | `default` | 9 (phone 15×600) + 10 (rating) + 4 (reviews 4.13) + 8 (site) + 3 (ad 2.8) + 4 (compl.) − 10 (undeliverable) | **28** |
| D | `needs_website` | 12 (phone) + 10 (rating) + 8 (reviews 8.26) + 20 (gap 40×500) + 4 | **54** |
| D | `runs_ads` | 3 (phone) + 5 (rating) + 4 (reviews) + 5 (site) + 32 (ad 45×700 = 31.5) − 5 | **44** |
| D | `contactable` | 21 (phone 35×600) + 4 (compl.) − 15 | **10** |

Fifth golden case, **D′** = D with `status_text = "Permanently closed"`: the `closed` part is −100 in every profile, raw totals are −72, −46, −56, −90, and each result ends with a `floor` part of +72, +46, +56, +90 and **total 0**.

Golden tests assert the total, the ordered part names, each part's points, and each reason string.

## B5. Test plan (scoring)

| Test | Proves |
|---|---|
| `test_golden_leads` | The 20 results in B4 (5 leads × 4 profiles): totals, parts, reasons |
| `test_signal_tables` | Every branch of every signal in B2, one case per listed value |
| `test_curves` | The reference values for `rating` and `reviews` in B2 |
| `test_parts_sum_to_total` (property) | For random leads and every profile: `sum(points) == total` and `0 <= total <= 100` |
| `test_monotonic_rating` (property) | Raising `rating` (all else equal) never lowers the total in any built-in profile |
| `test_monotonic_reviews` (property) | Same for `review_count` |
| `test_better_contact_never_hurts` (property) | Adding `MX_OK` to an email, or changing the line type to `MOBILE`, never lowers the total |
| `test_penalties_never_raise` (property) | A closed status never raises the total in any profile; setting `mismatch` never raises it in profiles that weight `website_mismatch` negatively (`needs_website` treats a wrong site as an opportunity by design) |
| `test_deterministic` (property) | Two calls with equal input return equal `LeadScore` objects; contact order in `W.contacts` does not matter |
| `test_unknown_is_not_negative` | A lead that was never crawled (`website = None`, kind `SITE`) gets no penalty parts, and reasons say "not checked/not confirmed" |
| `test_max_reachable` | For each built-in profile a constructed best-case lead scores exactly 100 |
| `test_builtin_profiles_valid` | Every built-in passes `validate_profile` rules 2 to 4 |
| `test_validate_profile_errors` | Unknown signal, wrong sign, non-integer, sum ≠ 100, bad name, built-in name: each rejected with a message naming the problem; all violations reported together |
| `test_custom_profile_scoring` | A custom profile loaded with `with_custom` scores as specified and does not alter the original scorer |
| `test_unknown_profile_raises` | `score(lead, "nope")` raises `InvalidInput` |
| `test_scorer_is_pure` | Module imports nothing from `httpx`, `asyncio`, `datetime.now`, `random` (import-linter plus a grep-style assertion) |

## B6. Acceptance criteria (scoring)

- [ ] `mypy --strict`, ruff, and import-linter pass; `scoring` imports only `domain` and the standard library.
- [ ] All tests in B5 pass; line coverage of `scoring` is at least 95 %.
- [ ] All arithmetic from signal value to total is integer arithmetic as written in B1; the only float operations are the `rating` and `reviews` curves.
- [ ] Scoring 10 000 leads takes under 1 s on the development machine.
- [ ] Every `ScorePart.reason` is one of the strings in B2 (or the `floor` reason); no reason contains personal data beyond what the lead already holds.
- [ ] Adding a profile requires no code change outside data.

## B7. Pitfalls to design against (scoring)

1. **Failed check counted as "absent".** A site that was not crawled or an MX check that did not run must score 0 on that signal, not trigger a penalty (overview rule 5, `CheckOutcome`).
2. **Falsy defaults.** `review_count = 0`, `rating = 0.0`, and `https = False` are real values; test for `is None`, never truthiness (research 03 §9).
3. **Float drift.** `15 * 0.7` style arithmetic gives platform-dependent half-way cases; use permille integers.
4. **Python `round()`** is banker's rounding. Use the half-up formulas given.
5. **Contact order.** Facts are computed with `any`/`all`/sets, so tuple order cannot change a score.
6. **Mutually exclusive signals in one profile.** `has_site` and `website_gap` can both be weighted by a custom profile; that is allowed but the maximum becomes unreachable. Validation does not forbid it; the settings UI should show the reachable maximum.
7. **Stale persisted scores.** A stored score belongs to the profile definition at scoring time. When a custom profile changes, scores under that name must be recomputed (cheap: pure and fast). Owner: 05-storage and 06-jobs.
8. **Locale.** Closed-status matching is English only and depends on `hl=en`.
9. **Pixels are not campaigns.** Wording in reasons and UI says "installed", never "is advertising".

---

# C. Contract change requests and proposed settings

**Resolved — see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md).** All nine requests are in 01, with these modifications: CCR-4 uses the enum `TruncationReason` (`max_depth`, `min_cell_size`, `max_cells`) and the name `cells_truncated` (also used by 06); CCR-6 is the port `GeocodeCache`; CCR-7 adds `Scorer.with_custom` to the port; CCR-8 allows `saturation_threshold` 1..200 because spike S1 observed a per-search cap of 145. The settings below are in 01 §7.3. Original requests, for reference:

| # | Request | Why | Fallback if rejected |
|---|---|---|---|
| CCR-1 | `GeoArea.radius_m: int \| None = None`, set only for radius locations | `initial_cells(area, options)` and `is_in_area` cannot know the circle otherwise | Planner keeps all bbox cells; `is_in_area` takes an extra `radius_m` argument that the orchestrator passes from `JobSpec.location` |
| CCR-2 | List two pure coverage functions in §4.3 next to `haversine_m`: `distance_from_center_m(area, point) -> float \| None` and `is_in_area(area, point, *, strict_clip) -> bool` | Pipeline step 2 computes both; one definition avoids divergence between jobs, API, and export | `jobs` re-implements the A5 table |
| CCR-3 | `GridPlanner.can_split(self, cell: Cell, options: GridOptions) -> bool`; pipeline step 2 condition becomes "saturated and `can_split` and budget allows" | Carries the minimum cell size floor together with the depth rule | Floor is not enforced; only `max_depth` limits splitting |
| CCR-4 | `JobRepo.finish_cell(..., truncated_reason: str \| None = None)` with values `max_depth`, `min_cell_size`, `max_cells`; `Progress.cells_truncated: int` | A saturated cell that could not split is a coverage loss and must be visible (overview rule 4 in spirit) | Orchestrator logs a warning only; UI cannot show it |
| CCR-5 | New error `GeocoderUnavailable(LeadAtlasError)`; document that `Geocoder.resolve` raises `LocationNotFound`, `InvalidInput` (area limits), or `GeocoderUnavailable` | Network failure is not "not found" | Coverage defines the class locally in `coverage/errors.py` as a `LeadAtlasError` subclass |
| CCR-6 | New port `GeocodeCache` (implemented by `storage`): `async get(key: str, max_age_s: int) -> GeoArea \| None`, `async put(key: str, area: GeoArea) -> None`; table `geocode_cache` in 05-storage | Persistent cache required by the plan and by the Nominatim usage policy | In-memory cache only (lost on restart) |
| CCR-7 | New model `ScoreProfile` (B3) in `domain.models`; port `ScoreProfileRepo` (`storage`): `async list() -> Sequence[ScoreProfile]`, `async save(profile) -> None`, `async delete(name: str) -> None`; add `Scorer.profile_names() -> tuple[str, ...]` | Custom profiles via `/settings/scoring`; validation of `JobSpec.score_profile` | Built-in profiles only |
| CCR-8 | Validation ranges on `GridOptions`: `initial_cell_km` 0.2..50, `max_depth` 0..8, `max_cells` 1..5000, `saturation_threshold` 1..120 (accepted as 1..200) | The planner assumes them | Planner raises `InvalidInput` itself |
| CCR-9 | Note in §6 step 1 for 05/06: `add_cells` preserves sequence order and `claim_next_cell` returns cells in insertion order (children after existing cells) | Centre-first ordering is lost otherwise. 05-storage already persists `job_cell.ordinal` and claims by `(depth, ordinal)`, which satisfies this; the request is only to state it in the contract | Order is best effort |

Proposed settings (prefix `LEADATLAS_`, added to §7):

| Setting | Default | Reason |
|---|---|---|
| `nominatim_base_url` | `https://nominatim.openstreetmap.org` | Self-hosted instance or test server |
| `nominatim_contact` | `None` | Optional contact appended to the User-Agent, as the usage policy recommends; never sent unless set |
| `nominatim_timeout_s` | 10 | Per request |
| `geocode_cache_ttl_s` | 15 552 000 | 180 days |
| `coverage_max_area_km2` | 200 000 | Hard reject above; just over the 200 km radius box |
| `coverage_warn_area_km2` | 10 000 | `very_large_area` warning |
| `coverage_target_cells_per_side` | 3 | Derived grid is about 3 × 3 |
| `coverage_cell_km_min` / `coverage_cell_km_max` | 0.5 / 20.0 | Bounds for the derived initial cell size |
| `coverage_min_cell_m` | 200 | Child side floor for splitting |
| `warn_searches_without_proxy` | 50 | Threshold for `large_job_no_proxies` |
| `est_search_s_fast` | 3.0 / 18.0 | A7 |
| `est_search_s_browser` | 12.0 / 36.0 | A7 |
| `est_places_per_search` | 15 / 60 | A7 |
| `est_detail_fraction` | 0.2 / 0.7 | A7 |
| `est_detail_s_per_place` | 0.5 | A7 |
| `est_split_factor_high` | 3.0 | A7 |
| `est_site_fraction` | 0.6 | A7 |
| `est_site_s` | homepage 2, key_pages 6, deep 15 | A7 |

Scoring adds no settings: curve constants (3.0, 4.5, 500) and built-in weights are code-level data covered by golden tests; tuning is done with custom profiles.
