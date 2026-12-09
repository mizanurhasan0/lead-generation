# 01. Contracts

Everything here lives in `backend/src/leadatlas/domain/`. It is written first (task T0.2) and frozen before parallel work starts. A module that needs a contract change files a **contract change request** (see [12-tasks.md](12-tasks.md)); it does not edit `domain/` itself.

Signatures below are normative for names, fields, types and defaults. Docstrings and validators are added during implementation. Phase 1 reconciliation of all module requests: [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md) (cited as `D:<id>`).

## 1. Conventions

- All models are Pydantic v2 with `ConfigDict(frozen=True, extra="forbid")` unless stated.
- Collections in models are tuples or frozensets. Mapping fields are typed `Mapping[K, V]`, validated into an immutable `FrozenMap` and serialized as a plain dict.
- **Defaults (D:X1).** Every model field (sections 3 and 4) whose type includes `None` defaults to `None`; no field is "required but nullable". Non-nullable fields are required unless a default is written below. A collection defaults to empty only where `= ()` / `= {}` is written (diagnostics and union fields); other collections are required, because an empty collection means "known to be empty".
- Timestamps are timezone-aware UTC `datetime` (naive values are rejected, others converted to UTC). Durations are seconds as `float` or `int` with an `_s` suffix; milliseconds use `_ms`.
- IDs are `uuid.UUID` wrapped in `NewType`: `BusinessId`, `WebsiteId`, `JobId`, `ContactId`, `CampaignId`, `UserId`, `ExportId`; `CellId` is a string (see 03 A3).
- Country codes are ISO 3166-1 alpha-2 upper case. Language codes are ISO 639-1, exactly two lower-case letters (`^[a-z]{2}$`); region subtags are not accepted in v1 (D:X3).
- Unknown values are `None`. Empty collections mean "known to be empty".
- All I/O functions are `async`. Pure logic is sync.
- Time and randomness are injected (`Clock`, `Rng`) so tests are deterministic. No module calls `datetime.now()`, `time.sleep()`, `asyncio.sleep()`, or `random.*` directly.
- Blocks, timeouts, and remote failures are **data** (returned in results). Exceptions are for programmer errors, invalid configuration, and broken invariants (section 5 lists the exceptions).

## 2. Enums (`enums.py`)

All are `StrEnum` with lower-case values equal to the member name.

```python
class CollectMode:   FAST, DETAILED, HYBRID
class EnrichMode:    OFF, HOMEPAGE, KEY_PAGES, DEEP            # declaration order = depth order
class JobStatus:     PENDING, RUNNING, COMPLETED, PARTIAL, FAILED, CANCELLED
class StopReason:    MAX_DURATION, BLOCKED, CANCELLED, ERROR_BUDGET, MAX_RESULTS, FORMAT_CHANGED
class JobStage:      QUEUED, PLANNING, COLLECTING, DETAILING, ENRICHING, SCORING, DONE
class CellStatus:    PENDING, RUNNING, DONE, SPLIT, BLOCKED, FAILED, SKIPPED
class TruncationReason: MAX_DEPTH, MIN_CELL_SIZE, MAX_CELLS  # saturated cell that could not split
class PlaceSource:   FAST_SEARCH, SEARCH_STATE, SEARCH_XHR, PLACE_STATE, DETAIL_RPC
class WebsiteKind:   NONE, SITE, SOCIAL_ONLY, DIRECTORY, INVALID
class FetchStatus:   HTTP, RENDERED, BLOCKED, TIMEOUT, DNS_ERROR, SSL_ERROR, TOO_LARGE,
                     NON_HTML, UNSAFE_TARGET, BUDGET_EXHAUSTED, ERROR
class PageKind:      HOME, CONTACT, ABOUT, LEGAL, OTHER
class ContactKind:   EMAIL, PHONE, SOCIAL
class SocialPlatform: LINKEDIN, FACEBOOK, INSTAGRAM, X, YOUTUBE, TIKTOK, PINTEREST,
                      WHATSAPP, TELEGRAM, THREADS, GITHUB
class ContactFlag:   OWN_DOMAIN, ROLE, FREE_MAIL, DISPOSABLE, MX_OK, MX_FAIL,
                     FROM_HREF, IN_FOOTER, ON_HOMEPAGE, ON_CONTACT_PAGE, LISTING_MATCH
class PhoneLineType: MOBILE, FIXED_LINE, FIXED_OR_MOBILE, VOIP, TOLL_FREE, PREMIUM_RATE,
                     SHARED_COST, UAN, PAGER, UNKNOWN
class EmailHost:     GOOGLE_WORKSPACE, MICROSOFT_365, ZOHO, OTHER, NONE
class BlockKind:     CAPTCHA, UNUSUAL_TRAFFIC, HTTP_429, HTTP_403, HTTP_5XX, CONSENT_WALL,
                     EMPTY_ANOMALY, BOT_WALL, TIMEOUT, CONNECTION
class FailureCause:  CAPTCHA, UNUSUAL_TRAFFIC, HTTP_429, HTTP_403, HTTP_5XX, BOT_WALL,
                     TIMEOUT, CONNECTION, EMPTY_HTML, OTHER
class BreakerState:  CLOSED, OPEN, HALF_OPEN
class Cms:           WORDPRESS, SHOPIFY, WIX, SQUARESPACE, WEBFLOW, OTHER
class Pixel:         META, GOOGLE_ADS, GOOGLE_ANALYTICS, BING_ADS, LINKEDIN_INSIGHT, TIKTOK
class LeadSort:      SCORE, DISTANCE, RATING, REVIEW_COUNT, LAST_SEEN, NAME
class ExportFormat:  CSV, XLSX, JSON                       # JSON = NDJSON (07 §5)
class ExportProfile: COMPACT, FULL
class ExportStatus:  PENDING, RUNNING, READY, FAILED, EXPIRED
class JobSignalType: PROGRESS, CELL, BLOCK, STATUS
class CanaryMode:    FAST, BROWSER
class CanaryOutcome: PASS, WARN, FAIL, BLOCKED, ERROR, SKIPPED
class DriftSource:   CANARY, JOB
class UserRole:      ADMIN, MEMBER
class Weekday:       MONDAY .. SUNDAY
```

`cause_from_block` (06 B3.1) maps same-named `BlockKind` members to `FailureCause`; `CONSENT_WALL` → `OTHER`, `EMPTY_ANOMALY` → `EMPTY_HTML`.

## 3. Value objects and models (`models/`)

Shorthand: `X | None` fields default to `None` (section 1) and the default is not repeated.

### 3.1 Geography

```python
class GeoPoint:  lat: float (-90..90)   lng: float (-180..180)
class BBox:      min_lat, min_lng, max_lat, max_lng: float     # min < max, validated
                 def contains(p: GeoPoint) -> bool             # inclusive edges
                 def center() -> GeoPoint
class Cell:      id: CellId            # deterministic, see 03-coverage-scoring
                 bbox: BBox
                 center: GeoPoint
                 zoom: int (1..21)
                 depth: int (>=0)       # 0 = initial grid
                 parent_id: CellId | None
class GeoArea:   name: str
                 center: GeoPoint
                 bbox: BBox
                 country_code: str | None
                 radius_m: int | None (100..200_000)   # set only for radius locations
                 source: str            # "nominatim", "literal", "cache"
```

Location input is a discriminated union on `kind`:

```python
class CityLocation:    kind="city";   name: str (non-empty); country_code: str | None
class RadiusLocation:  kind="radius"; center: GeoPoint; radius_m: int (100..200_000)
class BBoxLocation:    kind="bbox";   bbox: BBox
LocationSpec = CityLocation | RadiusLocation | BBoxLocation
```

### 3.2 Place (parsed from Google Maps, not yet persisted)

```python
class PlaceIds:
    place_id: str | None        # "ChIJ..." form
    cid: str | None             # decimal string; derived from data_id in search records (02 §1.4)
    data_id: str | None         # "0x...:0x..." form
    def dedup_key() -> str | None   # "pid:<place_id>" else "cid:<cid>" else "did:<data_id>" else None

class Address:
    full, street, city, postal_code, region: str | None
    country_code: str | None

class Place:
    ids: PlaceIds
    name: str (non-empty)
    primary_category: str | None
    categories: tuple[str, ...] = ()
    address: Address = Address()
    location: GeoPoint | None
    phone_raw: str | None               # as shown by Google, not normalized
    website_url: str | None             # unwrapped from Google redirect links
    rating: float | None (0..5)
    review_count: int | None (>=0)
    price_level, status_text, plus_code, timezone, description: str | None
    hours: Mapping[Weekday, tuple[str, ...]] | None   # raw slot text per day; {} = known empty
    maps_url, reservation_url, order_url, menu_url, thumbnail_url: str | None
    attributes: Mapping[str, tuple[str, ...]] = {}    # "about" groups -> enabled options
    source: PlaceSource
    fetched_at: datetime
```

`Place.name` is the only required content field. A record without a name or without any id is discarded by the parser and counted as a warning.

### 3.3 Normalized and derived values

```python
class PhoneNumber:
    e164: str                    # "+8801712345678"
    national: str
    country_code: str            # region, e.g. "BD"
    line_type: PhoneLineType
    is_valid: bool

class CheckOutcome:
    succeeded: bool              # the check itself ran to a conclusion
    valid: bool | None           # the value is well formed (None if not succeeded)
    exists: bool | None          # the thing exists (None if not succeeded or not applicable)
    reason: str | None
    # enforced invariant (only this one): succeeded is False  =>  valid is None and exists is None

MailCheck = tuple[CheckOutcome, EmailHost | None]      # what DomainVerifier returns per domain

class Contact:
    kind: ContactKind
    value: str                   # email lower-case; phone E.164; social canonical URL
    platform: SocialPlatform | None     # set iff kind == SOCIAL
    sources: tuple[str, ...]     # page URLs where it was found, max 10
    confidence: float (0..1)
    is_official: bool            # confidence >= threshold AND best of its kind/platform
    flags: frozenset[ContactFlag] = frozenset()

class TechProfile:
    cms: Cms | None
    pixels: frozenset[Pixel] = frozenset()
    mobile_friendly: bool | None
    https: bool | None

class ListingHints:              # what the Maps listing tells the crawler
    name: str
    phone_e164: str | None
    category: str | None
    country_code: str | None

class WebsiteProfile:
    domain: str                  # registrable domain, lower case, no "www." (validated)
    start_url: str
    final_url: str | None
    fetch_status: FetchStatus
    enrich_mode: EnrichMode      # depth it was crawled with; never OFF (validated)
    pages_crawled: int (>=0)
    title: str | None
    description: str | None
    contacts: tuple[Contact, ...]
    tech: TechProfile | None
    mismatch: bool = False       # wrong-website guard fired; contacts are empty (validated)
    email_host: EmailHost | None
    error: str | None
    crawled_at: datetime

class ScorePart:   name: str; points: int; reason: str
class LeadScore:   total: int (0..100); profile: str; parts: tuple[ScorePart, ...]
class ScoreProfile:              # 03 B3; sum and catalogue rules are checked by scoring
    name: str                    # ^[a-z][a-z0-9_]{1,31}$
    label: str                   # 1..60 chars
    description: str = ""        # up to 300 chars
    weights: Mapping[str, int]   # signal -> weight (-100..100); a missing signal has weight 0
```

Contact selection (`domain/selection.py`, pure, 07-CR2):

```python
def ranked_contacts(site: WebsiteProfile | None, kind: ContactKind,
                    platform: SocialPlatform | None = None) -> tuple[Contact, ...]
        # empty when site is None or site.mismatch; order: is_official first,
        # confidence descending, value ascending
def best_contact(site, kind, platform=None) -> Contact | None   # first of ranked_contacts
```

### 3.4 Blocks and collection results

```python
class BlockSignal:
    kind: BlockKind
    target: str                  # rate-limit / breaker key, e.g. "google.search"
    detail: str | None           # short machine code, never page content
    observed_at: datetime

class CellQuery:
    keyword: str
    cell: Cell
    language: str = "en"         # v1: collectors force hl=en and warn otherwise (02 §4.1)
    country_code: str | None     # area.country_code, else JobSpec.country_code
    max_results: int | None (>=0)    # remaining budget for the job, or None
    saturation_threshold: int = 100 (1..200)   # from GridOptions.saturation_threshold

class CollectResult:
    places: tuple[Place, ...]    # everything gathered, even when block is set
    saturated: bool              # rule in section 6, step 2
    pages_fetched: int (>=0)
    block: BlockSignal | None
    warnings: tuple[str, ...] = ()
    fallback_hits: Mapping[str, int] = {}    # parser drift counts, summed over pages

class DetailResult:
    place: Place                 # merged; unchanged when block or nothing found;
                                 # source = the payload that last filled a field
    filled: frozenset[str] = frozenset()    # field names that were filled
    block: BlockSignal | None
    warnings: tuple[str, ...] = ()
    fallback_hits: Mapping[str, int] = {}

class ParseResult:
    places: tuple[Place, ...]
    raw_count: int = 0 (>=0)     # raw items in the located container (02 §2.3)
    warnings: tuple[str, ...] = ()
    fallback_hits: Mapping[str, int] = {}    # field name -> times a non-primary path won
```

### 3.5 Fetching

```python
class FetchResult:
    status: FetchStatus
    url: str
    final_url: str | None
    http_status: int | None (100..599)
    content_type: str | None
    headers: tuple[tuple[str, str], ...] = ()   # allow-listed, lower-case names (04 CCR-1)
    html: str | None
    elapsed_ms: int (>=0)
    error: str | None            # short prefixed text, e.g. "dns: no such host"

class PageDoc:                   # one fetched page handed to extractors
    url: str
    html: str
    is_homepage: bool
    page_kind: PageKind
```

### 3.6 Jobs

```python
class GridOptions:
    initial_cell_km: float | None (0.2..50)   # None = derive from area size
    max_depth: int = 4 (0..8)
    saturation_threshold: int = 100 (1..200)
    strict_clip: bool = True
    max_cells: int = 400 (1..5000)            # per (job, keyword), initial cells plus children

class JobSpec:
    name: str (non-empty)
    keywords: tuple[str, ...]                 # stripped, deduplicated in order; 1..20, each 2..120 chars
    location: LocationSpec
    country_code: str | None                  # hint for radius/bbox; must equal a city's country_code when both set
    language: str = "en"
    collect_mode: CollectMode = HYBRID
    enrich_mode: EnrichMode = KEY_PAGES
    verify_emails: bool = True
    detect_tech: bool = True
    max_results: int | None (>=1)
    max_duration_s: int = 3600 (>=1)          # budget per run (06 D7)
    grid: GridOptions = GridOptions()
    score_profile: str = "default"

class Progress:
    stage: JobStage
    cells_total, cells_done, cells_blocked, cells_truncated: int = 0 (>=0)
    places_found: int = 0        # unique in this job
    places_new: int = 0          # not seen in any earlier job
    details_total, details_done, websites_total, websites_done: int = 0
    updated_at: datetime

class Job:
    id: JobId
    spec: JobSpec
    status: JobStatus
    stop_reason: StopReason | None          # set iff status in {PARTIAL, CANCELLED} (validated)
    error: str | None                       # set iff status == FAILED (validated)
    progress: Progress
    area: GeoArea | None                    # stored after planning; reused on resume
    created_by: UserId | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

class JobCounts:                 # truth read from rows, used on (re)start and finish
    cells: Mapping[CellStatus, int] = {}    # missing status = 0
    cells_by_keyword: Mapping[str, int] = {}   # cell rows ever created per keyword (budget)
    cells_truncated: int = 0
    results_total: int = 0
    results_in_area: int = 0
    results_new: int = 0

class CellRecord:                # one job_cell row (GET /jobs/{id}/cells)
    keyword: str
    cell: Cell
    status: CellStatus
    attempts: int = 0; found: int = 0; new: int = 0
    truncated_reason: TruncationReason | None
    claimed_at: datetime | None
    finished_at: datetime | None

class PlanEstimate:              # shown before a job starts
    cells: int
    searches: int                # cells * keywords, before any split
    est_duration_s_low: int
    est_duration_s_high: int     # >= low (validated)
    warnings: tuple[str, ...] = ()
```

### 3.7 Lead view and queries (read models used by API, export, scoring, jobs)

```python
class LeadView:
    business_id: BusinessId
    place: Place                         # latest merged values
    phone: PhoneNumber | None
    website_kind: WebsiteKind
    website: WebsiteProfile | None
    distance_m: float | None (>=0)       # from the job's center, when read in a job context
    in_area: bool | None
    score: LeadScore | None
    first_seen_at: datetime
    last_seen_at: datetime

class LeadFilter:                        # 05 §8.1; every field optional; set fields are AND-ed
    job_id: JobId | None
    business_ids: frozenset[BusinessId] | None      # 1..1000
    q: str | None                                    # 2..100 chars after strip
    country: str | None                              # ISO alpha-2
    city, category: str | None
    has_email, has_verified_email, has_phone: bool | None
    phone_line_type: frozenset[PhoneLineType] | None # any of; not empty
    has_website: bool | None
    website_kind: frozenset[WebsiteKind] | None      # any of; not empty
    has_social: bool | None
    min_rating: float | None (0..5)
    min_reviews: int | None (>=0)
    min_score: int | None (0..100)
    score_profile: str | None
    has_pixels: bool | None
    pixels: frozenset[Pixel] | None                  # any of; not empty
    cms: frozenset[Cms] | None                       # any of; not empty
    in_area: bool | None                             # needs no job_id: True = in area in at least one linked job, False = out of area in every linked job
    bbox: BBox | None
    seen_after: datetime | None
    sort: LeadSort = LAST_SEEN                       # DISTANCE requires job_id
    descending: bool | None                          # None = the sort's default direction

class PageRequest:
    limit: int = 50 (1..200)
    cursor: str | None
    with_total: bool = False                         # honoured only when cursor is None

class Page[T]:
    items: tuple[T, ...]
    next_cursor: str | None                          # None = last page
    total: int | None (>=0)                          # None = not requested or not available
    total_is_lower_bound: bool = False               # requires total (validated)
```

The score profile used for `LeadView.score`, `min_score` and the score sort is `flt.score_profile`, else the job's `spec.score_profile` when `job_id` is set, else `"default"`.

### 3.8 Operations and health (06, 07)

```python
class BreakerRecord:             # persisted breaker state per target (06 B3.1)
    target: str
    state: BreakerState = CLOSED
    consecutive_failures: int = 0
    multiplier: int = 1 (1..)
    last_cause: FailureCause | None
    opened_at, open_until: datetime | None
    trials_started, trials_succeeded: int = 0
    last_trial_at: datetime | None
    updated_at: datetime

class CanaryRun:                 # 06 B5.4
    id: UUID
    mode: CanaryMode
    started_at: datetime; finished_at: datetime | None; duration_ms: int | None
    outcome: CanaryOutcome
    reasons: tuple[str, ...] = ()
    places: int = 0
    fill_rates: Mapping[str, float] = {}; fallback_ratios: Mapping[str, float] = {}
    block_kind: BlockKind | None
    format_changed: bool = False
    next_due_at: datetime

class DriftSample:               # 06 B5.4 / B5.5
    id: UUID
    source: DriftSource
    ref_id: str | None           # job id or canary run id
    stage: JobStage | None       # COLLECTING or DETAILING for job samples
    recorded_at: datetime
    places: int = 0
    fill: Mapping[str, int] = {}; fallback_hits: Mapping[str, int] = {}
    warnings: int = 0
    format_changed: bool = False

class BlockEvent:  target: str; kind: BlockKind; detail: str | None; job_id: JobId | None; observed_at: datetime
class QueueStats:  ready: Mapping[str, int] = {}; running: Mapping[str, int] = {};
                   oldest_ready_age_s: float | None; dead_24h: int = 0
class JobSignal:   job_id: JobId; type: JobSignalType; data: Mapping[str, JsonValue] = {}

class ExportFile:                # 07-CR1
    id: ExportId
    status: ExportStatus
    fmt: ExportFormat
    profile: ExportProfile
    filter: LeadFilter
    row_count, size_bytes: int | None (>=0)
    sha256: str | None           # 64 lower-case hex
    path: str | None             # relative to export_dir, never absolute
    error: str | None
    created_by: UserId | None
    created_at: datetime
    finished_at, expires_at: datetime | None
    # validated: READY => row_count, size_bytes, sha256, path set; FAILED => error set

class SweepResult: counts: Mapping[str, int] = {}; expired_export_paths: tuple[str, ...] = ()
```

### 3.9 Open data and the lead board (`models/open_data.py`)

`opendata` is the second lead source (Overture Maps places). The board and `webview/` are a stopgap
until the Phase 2 API and dashboard exist.

```python
class OpenPlace:       source_id, name: str; category, category_path, address: str | None
                       location: GeoPoint; phone: PhoneNumber | None
                       email, website_url, social_url: str | None
                       confidence: float | None (0..1)     # None when not stated, never 0
class LeadSourceFilter: ALL, GOOGLE, OVERTURE
class LeadBoardSort:    PRIORITY, REVIEWS, RATING, DISTANCE   # DISTANCE needs a reference
class LeadBoardQuery:  source, text, category, has_phone, has_email, has_website, no_website,
                       sort, offset, limit
                       areas: tuple[str, ...]      # up to 3 keys of dhaka_areas; any of them
                       near_lat, near_lng: float | None   # together or not at all
                       min_confidence: float = 0   # hides known values below it, never unknown
                       mobile_only, has_social: bool       # phone is a mobile; a social page is known
                       min_rating: float | None (0..5), min_reviews: int | None  # Google leads only
                       exclude: tuple[str, ...]    # up to 5 names, 60 chars; part of a name hides it
                       reference -> (lat, lng) | None     # near point, else first area centre
class LeadBoardRow:    source, key, name, contact and listing fields, score | confidence,
                       has_own_site, also_in_overture, also_in_osm, score_reasons
                       distance_km: float | None  # from the query's reference
class SearchIntent:    category, text, areas, has_website | has_phone | has_email: bool | None,
                       near, sort, min_rating, min_reviews, mobile_only, has_social, exclude,
                       understood: tuple[Understood, ...], ignored
                       # understand_search(line): one typed line, read by fixed rules, no I/O
class Suggestion:      label, kind ("area" | "kind"), line   # suggest(line): finish the last words
class LeadBoardPage:   rows, total, with_phone, with_email, no_website
```

## 4. Ports (`ports/`)

All are `typing.Protocol`. Implementations live in the named module. Fakes for every port live in `tests/fakes/` (in-memory repositories are written by the storage task together with the shared repository contract suite).

### 4.1 Infrastructure

```python
JsonValue = str | int | float | bool | Sequence[JsonValue] | Mapping[str, JsonValue] | None

class Clock:
    def now(self) -> datetime
    async def sleep(self, seconds: float) -> None

class Rng:
    def uniform(self, a: float, b: float) -> float
    def gauss(self, mu: float, sigma: float) -> float
    def shuffle[T](self, items: Sequence[T]) -> tuple[T, ...]

class RateLimiter:                                   # reliability
    async def acquire(self, target: str) -> None     # waits until allowed

class BreakerDecision:  allowed: bool; state: BreakerState; retry_after_s: float | None

class CircuitBreaker:                                # reliability
    async def allow(self, target: str) -> BreakerDecision
    async def record_success(self, target: str) -> None
    async def record_failure(self, target: str, cause: FailureCause) -> None

class Proxy:  url: SecretStr; scheme: str; label: str          # label never contains credentials
class ProxyPool:                                     # reliability
    def acquire(self, scope: str) -> Proxy | None    # None = direct connection
    def report(self, proxy: Proxy, ok: bool) -> None

class TaskQueue:                                     # jobs
    async def enqueue(self, task: str, payload: Mapping[str, JsonValue], *,
                      dedup_key: str | None = None, delay_s: float | None = None) -> None
    async def stats(self) -> QueueStats

class BrowserLifecycle:                              # maps, enrich
    async def close_contexts(self) -> int            # idempotent; returns how many were open

class JobSignals:                                    # jobs
    async def publish(self, signal: JobSignal) -> None
    def subscribe(self, job_id: JobId) -> AsyncIterator[JobSignal]
```

Target keys are fixed strings: `google.search`, `google.detail`, `nominatim`, and `site:<registrable domain>`.

`TaskQueue` delivery is at least once. A `dedup_key` that is already **waiting** makes `enqueue` a no-op; a duplicate of a **running** task is queued and never runs at the same time (06 A7.4). `delay_s` sets the earliest run time.

### 4.2 Maps

```python
class PlaceParser:                                   # maps, pure
    def parse_search(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult
    def parse_place(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult   # 0 or 1 place

class PlaceCollector:                                # maps
    mode: CollectMode
    async def collect(self, query: CellQuery) -> CollectResult

class DetailEnricher:                                # maps
    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult
```

`collect` and `enrich` never raise for remote conditions; they return what they have plus `block`. The only remote exception is `FormatChanged`. `source=None` lets the parser stamp its default (02 §2.1).

### 4.3 Coverage

```python
class Geocoder:                                      # coverage
    async def resolve(self, location: LocationSpec) -> GeoArea
        # raises LocationNotFound, InvalidInput (area limits), GeocoderUnavailable

class GridPlanner:                                   # coverage, pure
    def initial_cells(self, area: GeoArea, options: GridOptions) -> tuple[Cell, ...]
    def split(self, cell: Cell) -> tuple[Cell, ...]                 # exactly 4 children
    def can_split(self, cell: Cell, options: GridOptions) -> bool   # depth and size floor
    def estimate(self, area: GeoArea, spec: JobSpec) -> PlanEstimate

class GeocodeCache:                                  # storage
    async def get(self, key: str, max_age_s: int) -> GeoArea | None
    async def put(self, key: str, area: GeoArea) -> None

# coverage, pure functions; jobs receives them as injected callables
def haversine_m(a: GeoPoint, b: GeoPoint) -> float
def distance_from_center_m(area: GeoArea, point: GeoPoint | None) -> float | None
def is_in_area(area: GeoArea, point: GeoPoint | None, *, strict_clip: bool) -> bool
        # unknown point -> True; strict_clip False -> True; radius area -> distance <= radius_m;
        # otherwise area.bbox.contains(point)
```

### 4.4 Enrichment

```python
class SafeFetcher:                                   # enrich
    async def fetch(self, url: str, *, timeout_s: float, max_bytes: int) -> FetchResult

class PageRenderer:                                  # enrich
    async def render(self, url: str, *, timeout_s: float) -> FetchResult

class SiteCrawler:                                   # enrich
    async def crawl(self, website_url: str, hints: ListingHints, mode: EnrichMode) -> WebsiteProfile

class DomainVerifier:                                # enrich
    async def check_mail_domain(self, domain: str) -> MailCheck

class MailCheckApplier:                              # enrich, pure (04 §11.3)
    def apply(self, profile: WebsiteProfile, checks: Mapping[str, MailCheck]) -> WebsiteProfile

class WebsiteClassifier:                             # enrich, pure
    def classify(self, url: str | None) -> WebsiteKind
    def registrable_domain(self, url_or_host: str) -> str | None   # same function as WebsiteProfile.domain

class PhoneNormalizer:                               # enrich, pure
    def normalize(self, raw: str, default_region: str | None) -> PhoneNumber | None
```

Pure extractor functions (`enrich.extract`), each taking `PageDoc` and returning raw candidates, are specified in [04-enrich.md](04-enrich.md).

### 4.5 Scoring, export

```python
class Scorer:                                        # scoring, pure
    def score(self, lead: LeadView, profile: str) -> LeadScore      # unknown profile -> InvalidInput
    def profile_names(self) -> tuple[str, ...]
    def with_custom(self, profiles: Sequence[ScoreProfile]) -> Scorer   # validates; new instance

class Exporter:                                      # export
    async def export(self, leads: AsyncIterator[LeadView], *, fmt: ExportFormat,
                     profile: ExportProfile, dest: BinaryIO) -> int       # rows written
```

### 4.6 Repositories (storage)

```python
class UpsertResult:  business_id: BusinessId; created: bool; changed_fields: frozenset[str]

class BusinessRepo:
    async def upsert(self, place: Place, phone: PhoneNumber | None, website_kind: WebsiteKind, *,
                     website_domain: str | None = None) -> UpsertResult
    async def get(self, business_id: BusinessId) -> LeadView | None
    def search(self, flt: LeadFilter, page: PageRequest) -> Awaitable[Page[LeadView]]
    def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]
    async def mark_detail_checked(self, business_id: BusinessId, at: datetime) -> None

class WebsiteRepo:
    async def get_fresh(self, domain: str, max_age_s: int) -> WebsiteProfile | None
    async def save(self, profile: WebsiteProfile) -> WebsiteId

class JobRepo:
    async def create(self, spec: JobSpec, created_by: UserId | None) -> Job
    async def get(self, job_id: JobId) -> Job | None
    async def list(self, page: PageRequest) -> Page[Job]
    async def transition(self, job_id: JobId, *, expected: frozenset[JobStatus], to: JobStatus,
                         stop_reason: StopReason | None = None, error: str | None = None) -> bool
    async def prepare_resume(self, job_id: JobId) -> bool
    async def set_area(self, job_id: JobId, area: GeoArea) -> None
    async def update_progress(self, job_id: JobId, progress: Progress) -> None
    async def request_cancel(self, job_id: JobId) -> None
    async def is_cancel_requested(self, job_id: JobId) -> bool
    async def add_cells(self, job_id: JobId, keyword: str, cells: Sequence[Cell]) -> None
    async def claim_next_cell(self, job_id: JobId) -> tuple[str, Cell] | None      # keyword, cell
    async def finish_cell(self, job_id: JobId, keyword: str, cell_id: CellId, status: CellStatus, *,
                          found: int, new: int, truncated_reason: TruncationReason | None = None) -> None
    async def list_cells(self, job_id: JobId) -> Sequence[CellRecord]
    async def get_counts(self, job_id: JobId) -> JobCounts
    async def link_result(self, job_id: JobId, business_id: BusinessId, *, distance_m: float | None, in_area: bool) -> bool   # True if new to this job
    async def list_detail_candidates(self, job_id: JobId, *, required: frozenset[str],
                                     recheck_after_s: int) -> Sequence[tuple[BusinessId, Place]]
    async def reset_running_cells(self, job_id: JobId) -> int                      # for resume
    async def list_unfinished(self) -> Sequence[Job]                               # PENDING and RUNNING

class ScoreRepo:
    async def save_many(self, items: Sequence[tuple[BusinessId, LeadScore]]) -> None   # upsert on (business, profile)

class ScoreProfileRepo:
    async def list(self) -> Sequence[ScoreProfile]
    async def save(self, profile: ScoreProfile) -> None
    async def delete(self, name: str) -> None

class HealthRepo:                                    # 06 CR-10
    async def load_breaker(self, target: str) -> BreakerRecord | None
    async def save_breaker(self, record: BreakerRecord) -> None
    async def list_breakers(self) -> Sequence[BreakerRecord]
    async def delete_breakers_idle_since(self, before: datetime) -> int
    async def add_canary_run(self, run: CanaryRun) -> None
    async def last_canary_runs(self, mode: CanaryMode, limit: int) -> Sequence[CanaryRun]
    async def add_drift_sample(self, sample: DriftSample) -> None
    async def drift_samples_since(self, since: datetime) -> Sequence[DriftSample]
    async def add_block_event(self, event: BlockEvent) -> None
    async def recent_block_events(self, limit: int) -> Sequence[BlockEvent]
    async def touch_worker(self, worker_id: str, at: datetime) -> None
    async def last_worker_seen(self) -> datetime | None

class ExportRepo:                                    # 07-CR1
    async def create(self, flt: LeadFilter, fmt: ExportFormat, profile: ExportProfile,
                     created_by: UserId | None) -> ExportFile
    async def get(self, export_id: ExportId) -> ExportFile | None
    async def set_running(self, export_id: ExportId) -> None
    async def set_ready(self, export_id: ExportId, *, row_count: int, size_bytes: int, sha256: str,
                        path: str, expires_at: datetime) -> None
    async def set_failed(self, export_id: ExportId, error: str) -> None
    async def list(self, page: PageRequest) -> Page[ExportFile]
    async def count_active(self, user_id: UserId | None) -> int                  # pending or running
    async def list_stale_running(self, before: datetime) -> Sequence[ExportFile]

class MaintenanceRepo:                               # 05 §12
    async def purge_business(self, business_id: BusinessId) -> bool
    async def purge_job(self, job_id: JobId, *, delete_businesses: bool) -> int
    async def forget_email(self, email: str, *, suppress: bool) -> int
    async def sweep(self, now: datetime) -> SweepResult
    async def reencrypt_secrets(self) -> int
```

Repository semantics that every implementation (SQL and in-memory) must keep:

- `transition` is one compare-and-set. It returns `False` when the job's status is not in `expected`; `NotFound` for an unknown job. Legal moves: `PENDING` → `RUNNING`, `CANCELLED`, `FAILED`; `RUNNING` → `COMPLETED`, `PARTIAL`, `FAILED`, `CANCELLED`; nothing else (a pair outside this table raises `InvalidInput`). `PARTIAL` needs `stop_reason`, `FAILED` needs `error` (else `InvalidInput`); `CANCELLED` without a reason stores `StopReason.CANCELLED`. Entering `RUNNING` sets `started_at` if null; a final status sets `finished_at`.
- `prepare_resume` (one transaction, guarded on `PARTIAL`, `CANCELLED`, `FAILED`): status `PENDING`, `stop_reason`/`error`/`finished_at` cleared, cancel flag cleared, `BLOCKED`/`FAILED`/`RUNNING` cells to `PENDING`, stage `QUEUED`. `False` when the guard fails.
- `add_cells` is idempotent and preserves sequence order; `claim_next_cell` returns cells by depth, then insertion order. `finish_cell` moves only a `RUNNING` cell (`PENDING` = release for retry; `RUNNING` as target raises `InvalidInput`).
- `get_fresh` applies the freshness rule of D:X10: conclusive statuses (`HTTP`, `RENDERED`, `TOO_LARGE`, `NON_HTML`, `UNSAFE_TARGET`) use `max_age_s`, others `min(max_age_s, website_failure_ttl_s)`.
- `UpsertResult.changed_fields` uses the names of 05 §4. Upserts never replace a non-null value with `None`.

## 5. Errors (`errors.py`)

```python
class LeadAtlasError(Exception)
class ConfigError(LeadAtlasError)              # bad settings at startup
class InvalidInput(LeadAtlasError)             # domain validation outside Pydantic
class LocationNotFound(LeadAtlasError)         # geocoder found nothing
class GeocoderUnavailable(LeadAtlasError)      # geocoder unreachable or answered unusably
class FormatChanged(LeadAtlasError)            # Google payload no longer parseable at all
class StorageError(LeadAtlasError)
class QueueError(LeadAtlasError)
class NotFound(LeadAtlasError)
class Conflict(LeadAtlasError)                 # e.g. cancel on a finished job
class OpenDataUnavailable(LeadAtlasError)      # open-data download or file unusable; old rows kept
```

`FormatChanged` is the only remote condition a collector raises, because retrying cannot help; the orchestrator turns it into a stage stop with `StopReason.FORMAT_CHANGED` and raises a health alert. `LocationNotFound` and `GeocoderUnavailable` come only from planning and end the job `FAILED` (resumable).

## 6. Pipeline (normative)

Implemented in `jobs`. Details and the state machine are in [06-jobs-reliability.md](06-jobs-reliability.md). Stop reasons have a scope (06 D2): `CANCELLED` and `MAX_DURATION` stop the job, the others stop the stage where they occur.

**Limiter and breaker ownership.** For every Google call `jobs` takes the process gate, then `CircuitBreaker.allow(target)`, then `RateLimiter.acquire(target)` for the **first** request of the call, and records **exactly one** `record_success` / `record_failure` per `collect` or `enrich` call, against `block.target` (or the call's own target when clean). Collectors acquire the limiter themselves for every further request (next page, retry, place page) and never touch the breaker. Website requests are paced and recorded inside `enrich` per hop (key `site:<domain>`); `nominatim` inside the geocoder.

1. **Plan.** `area = job.area` if stored, else `Geocoder.resolve(location)` and `JobRepo.set_area`. Keywords are already deduplicated by `JobSpec`. `GridPlanner.initial_cells` gives cells; for each keyword `add_cells` persists them as `PENDING` in planner order (nearest to the centre first). Stage `PLANNING`.
2. **Collect.** Collector = `collectors[spec.collect_mode]`. Loop: check cancel and deadline; `claim_next_cell`; gate, breaker, limiter as above; `PlaceCollector.collect(CellQuery(keyword, cell, language=spec.language, country_code=area.country_code or spec.country_code, max_results=<remaining budget>, saturation_threshold=spec.grid.saturation_threshold))`.
   - For each place: `phone = PhoneNormalizer.normalize(place.phone_raw, place.address.country_code or area.country_code or spec.country_code)`; `kind = WebsiteClassifier.classify(place.website_url)`; `domain = WebsiteClassifier.registrable_domain(url)` when `kind == SITE`; `BusinessRepo.upsert(place, phone, kind, website_domain=domain)`; `distance_m = distance_from_center_m(area, place.location)`; `in_area = is_in_area(area, place.location, strict_clip=spec.grid.strict_clip)`; `link_result`.
   - `saturated` (decided by the collector, D:S1): never on a block, `MAX_RESULTS`, cancellation, or when no returned place lies inside the cell. Our own page or scroll cap ⇒ saturated (time/iteration caps need `unique >= threshold // 2`). A natural end of the list ⇒ saturated only when `unique >= saturation_threshold`, because Google's own per-search cap (observed 120–145, not exact) also ends with a short page.
   - If `result.block`: record the failure, apply the retry policy (06 A5); after it the cell is `BLOCKED`. Places already returned are kept.
   - Else if `result.saturated` and `GridPlanner.can_split(cell, spec.grid)` and cells created for this keyword + 4 ≤ `max_cells`: `add_cells(children)` **then** `finish_cell(SPLIT)`.
   - Else `finish_cell(DONE)`; when it was saturated but could not split, pass `truncated_reason` (`MAX_DEPTH`, `MIN_CELL_SIZE`, `MAX_CELLS`, first match) so `cells_truncated` counts it. An empty result without a block is `DONE`.
3. **Detail** (mode `HYBRID` only). `list_detail_candidates(job_id, required={"phone_raw", "website_url", "hours"}, recheck_after_s=detail_recheck_ttl_s)`; for each, `DetailEnricher.enrich(place, needed)` under the `google.detail` gate, breaker and limiter; when `filled` is non-empty, normalize, classify and upsert again; always `mark_detail_checked` after a clean call.
4. **Enrich** (unless `EnrichMode.OFF`). Distinct registrable domains among `BusinessRepo.stream(LeadFilter(job_id=…, in_area=True, website_kind={SITE}, sort=DISTANCE))`; the nearest business per domain supplies `start_url` and `ListingHints`. A cached profile from `WebsiteRepo.get_fresh(domain, website_cache_ttl_s)` is reused only if `mismatch` is false and its `enrich_mode` is at least `spec.enrich_mode`; otherwise `SiteCrawler.crawl`. When `verify_emails`: `DomainVerifier.check_mail_domain` once per distinct email domain per run (only for emails lacking `MX_OK` and `MX_FAIL`), then `MailCheckApplier.apply`. When `detect_tech` is false the profile is saved with `tech=None`. `WebsiteRepo.save` once per domain, when crawled or changed.
5. **Score.** `scorer = Scorer.with_custom(ScoreProfileRepo.list())`; `score(lead, spec.score_profile)` for every in-area result; `ScoreRepo.save_many` in batches. Runs after every stop reason except `CANCELLED`.
6. **Finish.** `reset_running_cells`, `get_counts`, then the first match: stop reason `CANCELLED` → `CANCELLED`; any stop reason → `PARTIAL` with the first one; any cell `BLOCKED` → `PARTIAL(BLOCKED)`; any cell `FAILED` → `PARTIAL(ERROR_BUDGET)`; any cell `PENDING`/`RUNNING` → `FAILED` (invariant); otherwise `COMPLETED`. Truncated cells do not prevent `COMPLETED`, but `Progress.cells_truncated` reports them. An unexpected exception gives `FAILED` with `error`; rows already saved stay. All moves use `JobRepo.transition`.

Cancellation is cooperative: the orchestrator checks `is_cancel_requested` between cells, between detail calls, and between sites, cancels in-flight work, and calls `BrowserLifecycle.close_contexts()` on every browser owner.

## 7. Tunable defaults (`settings.py`)

Settings are one Pydantic `BaseSettings` class with prefix `LEADATLAS_`, assembled from one group per module. They are read from environment variables; a `.env` file in the working directory supplies lower-priority values, and an environment variable always overrides the file. Nested values are given as JSON or per key with `__`. Values below are defaults (a setting may have a non-`None` default and still accept `None`, written as the env value `null`); every number is non-negative unless stated.

### 7.1 Core (Google pacing, breaker, sites, crawl budgets, deployment)

| Setting | Default | Notes |
|---|---|---|
| `google_search_concurrency` | 1 | No proxies assumed |
| `google_search_min_interval_s` / `google_search_jitter_s` | 2.0 / 0.5 | Jitter ±0.5 s between search requests |
| `google_detail_concurrency` | 3 | |
| `google_detail_jitter_ms` | `IntRange(50, 150)` | |
| `fast_page_size` | 20 | Google's batch size (`7i`) |
| `fast_max_pages` | 10 | Hard cap 200 results per cell (D:S1, ADR-0001) |
| `block_retry_waits_s` | 30, 90 | Then the cell stays `BLOCKED` |
| `block_max_cells_before_stop` | 3 | Consecutive blocked cells stop the collect stage `BLOCKED` |
| `breaker_google_threshold` / `breaker_site_threshold` | 2 / 5 | Consecutive failures to open |
| `breaker_cooldown_s` | captcha 300, unusual_traffic 300, http_403 120, http_429 60, http_5xx 30, bot_wall 300, timeout 15, connection 20, empty_html 30, other 180 | Doubles on re-open |
| `breaker_cooldown_max_multiplier` | 16 | |
| `breaker_half_open_trials` | 2 | |
| `site_concurrency` / `site_min_interval_s` | 16 / 1.0 | Distinct domains in parallel / per domain |
| `fetch_timeout_s` / `fetch_max_bytes` / `fetch_max_redirects` | 10 / 2_097_152 / 5 | |
| `crawl_pages_key` / `crawl_pages_deep` / `crawl_deep_max_depth` | 6 / 20 / 2 | |
| `crawl_budget_s` | `CrawlBudget(key_pages=60, deep=120)` | `HOMEPAGE` uses `key_pages` |
| `render_concurrency` / `render_timeout_s` / `render_max_per_site` | 2 / 20 / 3 | |
| `website_cache_ttl_s` | 2_592_000 | 30 days, conclusive profiles |
| `official_confidence_threshold` | 0.6 | 0..1 |
| `nominatim_min_interval_s` | 1.0 | Usage policy |
| `http_user_agent` | `LeadAtlas/<version>` | Nominatim (plus `nominatim_contact`) |
| `database_url`, `secret_key` | none (`SecretStr`) | Required at runtime; `ConfigError` when used unset |
| `bind_host` / `cors_origins` | `127.0.0.1` / `()` | |

### 7.2 Maps (02 §15)

| Setting | Default |
|---|---|
| `maps_fast_enabled` | `true` |
| `maps_fast_transport` | `auto` (`httpx`, `in_page`, `auto`) |
| `maps_fast_user_agent` | `None` = the installed Chrome's own UA, read once at start (D:S4) |
| `maps_fast_timeout_s` | 15 |
| `maps_fast_off_after_failures` / `maps_fast_off_s` | 3 / 600 |
| `maps_saturation_min_in_cell` | 1 |
| `maps_empty_streak_limit` | 5 |
| `maps_force_hl_en` | `true` |
| `maps_browser_mode` | `headed_offscreen` (`headed_offscreen`, `headed`; never headless, D:S2) |
| `maps_limited_view_min_batch` | 10 |
| `maps_scroll_data_source` | `network` (`network`, `links`) |
| `maps_nav_timeout_s` / `maps_feed_wait_s` / `maps_state_wait_s` | 30 / 15 / 15 |
| `maps_scroll_max_iterations` / `maps_scroll_time_cap_s` / `maps_scroll_unchanged_limit` / `maps_scroll_settle_ms` | 40 / 60 / 3 / 2500 |
| `maps_place_page_concurrency` / `maps_collect_budget_s` | 2 / 300 |
| `maps_context_max_uses` / `maps_context_max_age_s` / `maps_browser_max_pages` | 50 / 1800 / 200 |
| `maps_detail_timeout_s` / `maps_detail_kill_threshold` / `maps_detail_kill_cooldown_s` | 10 / 3 / 120 |
| `maps_detail_allow_place_page` | `true` |
| `maps_detail_preview_enabled` | `false` (detail strategy P, the lightweight detail preview; unverified, so off) |
| `maps_max_payload_chars` | 8_000_000 |

### 7.3 Coverage (03 §C)

| Setting | Default |
|---|---|
| `nominatim_base_url` | `https://nominatim.openstreetmap.org` |
| `nominatim_contact` | `None` |
| `nominatim_timeout_s` | 10 |
| `geocode_cache_ttl_s` | 15_552_000 (180 days) |
| `coverage_max_area_km2` / `coverage_warn_area_km2` | 200_000 / 10_000 (warn ≤ max) |
| `coverage_target_cells_per_side` | 3 |
| `coverage_cell_km_min` / `coverage_cell_km_max` | 0.5 / 20.0 (min ≤ max) |
| `coverage_min_cell_m` | 200 |
| `warn_searches_without_proxy` | 50 |
| `est_search_s_fast` / `est_search_s_browser` | `FloatRange(3.0, 18.0)` / `FloatRange(12.0, 36.0)` |
| `est_places_per_search` | `IntRange(15, 60)` |
| `est_detail_fraction` | `FloatRange(0.2, 0.7)` |
| `est_detail_s_per_place` / `est_split_factor_high` / `est_site_fraction` | 0.5 / 3.0 / 0.6 |
| `est_site_s` | `EnrichSeconds(homepage=2, key_pages=6, deep=15)` |

### 7.4 Enrich (04 §17)

| Setting | Default |
|---|---|
| `site_user_agent` | `Mozilla/5.0 (compatible; LeadAtlas/<version>)` |
| `site_fetch_use_proxy` | `false` |
| `fetch_allowed_ports` | 80, 443, 8080, 8443 |
| `dns_timeout_s` / `dns_concurrency` | 5.0 / 8 |
| `mx_cache_ttl_s` / `mx_failure_cache_ttl_s` | 86_400 / 300 |
| `crawl_site_parallel` / `crawl_max_consecutive_failures` / `crawl_blind_probes` | 2 / 3 / 2 |
| `crawl_respect_robots` | `true` (D:X12) |
| `render_min_budget_s` / `render_networkidle_s` / `render_settle_s` | 5 / 2 / 8 |
| `contacts_max_per_kind` / `socials_max_per_platform` | 10 / 3 |
| `website_failure_ttl_s` | 86_400 (D:X10; used by storage and jobs) |

### 7.5 Storage (05 §17)

| Setting | Default |
|---|---|
| `db_pool_size` / `db_max_overflow` | 10 / 5 |
| `db_statement_timeout_ms` / `db_lock_timeout_ms` | 15_000 / 5_000 |
| `db_retry_attempts` / `db_stream_chunk_rows` | 3 / 500 |
| `lead_count_cap` | 10_000 |
| `retired_contact_retention_days` | 90 |
| `audit_retention_days` | 365 (`None` = keep) |
| `secret_key_previous` | `()` (`SecretStr` each) |

### 7.6 Jobs and reliability (06 §C6)

| Setting | Default |
|---|---|
| `job_concurrency` / `aux_task_concurrency` | 1 / 2 |
| `queue_poll_interval_s` / `queue_visibility_timeout_s` / `queue_heartbeat_interval_s` | 1.0 / 120 / 30 |
| `queue_single_worker` / `queue_done_retention_s` | `true` / 604_800 |
| `shutdown_grace_s` / `progress_min_interval_s` / `cancel_poll_interval_s` / `stop_grace_s` | 25 / 1.0 / 1.0 / 30 |
| `block_max_wait_s` | 600 |
| `error_budget_consecutive` / `error_budget_total` | 3 / 10 |
| `detail_recheck_ttl_s` | 2_592_000 |
| `sse_poll_interval_s` / `sse_heartbeat_s` | 2.0 / 15 |
| `breaker_trial_timeout_s` / `breaker_half_open_retry_s` / `breaker_entry_ttl_s` | 120 / 5 / 3_600 |
| `rate_buckets` | `{}` (target class → `TokenBucketSpec(capacity, refill_per_s)`) |
| `proxies` | `()` (`SecretStr` URLs) |
| `proxy_fail_threshold` / `proxy_quarantine_s` | 3 / 300 |
| `canary_enabled` | `true` |
| `canary_keyword` / `canary_center` / `canary_zoom` | `cafe` / `GeoPoint(40.7580, -73.9855)` / 15 |
| `canary_fast_interval_s` / `canary_browser_interval_s` / `canary_confirm_delay_s` | 21_600 / 86_400 / 900 |
| `canary_min_places` / `canary_max_fallback_ratio` | 10 / 0.20 |
| `canary_min_fill` | `CanaryFill`: critical `name` 1.0, `ids` 1.0, `location` 0.95, `primary_category` 0.90, `address.full` 0.85; important `rating` 0.60, `review_count` 0.60, `phone_raw` 0.30, `website_url` 0.25 |
| `drift_trip_min_places` / `drift_trip_min_fill` | 40 / 0.5 |
| `log_level` | `INFO` |

### 7.7 Export and CLI (07 §19)

| Setting | Default |
|---|---|
| `export_dir` | `./data/exports` |
| `export_ttl_s` / `export_batch_rows` | 604_800 / 500 |
| `export_csv_excel_text` | `true` |
| `cli_embedded_worker` / `cli_progress_interval_s` | `true` / 1.0 |

Webhook settings (`webhook_*`) and the API settings of 08 are added with Phase 2.

## 8. API surface (summary)

Full definitions are in [08-api.md](08-api.md). Listed here so backend and frontend specs agree. Prefix `/api/v1`. JSON bodies use the models above.

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` |
| Jobs | `POST /jobs/estimate`, `POST /jobs`, `GET /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `POST /jobs/{id}/resume`, `GET /jobs/{id}/events` (SSE), `GET /jobs/{id}/cells` |
| Leads | `GET /leads` (filter, sort, page), `GET /leads/{id}`, `GET /jobs/{id}/leads` |
| Exports | `POST /exports` (filter + format + profile), `GET /exports/{id}`, `GET /exports/{id}/download` |
| Outreach | `GET/POST /templates`, `PUT/DELETE /templates/{id}`, `GET/POST /campaigns`, `GET /campaigns/{id}`, `POST /campaigns/{id}/start`, `POST /campaigns/{id}/cancel`, `GET/POST/DELETE /suppressions`, `POST /suppressions/import` |
| Settings | `GET/PUT /settings/smtp`, `POST /settings/smtp/test`, `GET/PUT /settings/scoring`, `GET/PUT /settings/proxies`, `GET/POST/DELETE /users` |
| Health | `GET /health`, `GET /health/breakers`, `GET /health/canary`, `GET /health/parser` |

Error body for every non-2xx response: `{"error": {"code": str, "message": str, "details": object | null}}`.

## Changelog

Phase 1 reconciliation (2026-11-27), see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md):

- Conventions: nullable-default rule, `FrozenMap` mappings, `ExportId`, language codes stay two letters.
- Enums: new `TruncationReason`, `PageKind`, `LeadSort`, `ExportStatus`, `JobSignalType`, `CanaryMode`, `CanaryOutcome`, `DriftSource`; `PlaceSource.SEARCH_XHR`; `ContactFlag.LISTING_MATCH`; `BlockKind.TIMEOUT`, `BlockKind.CONNECTION`.
- Models: `GeoArea.radius_m`; `CellQuery.saturation_threshold`; `CollectResult.fallback_hits`; `DetailResult.warnings`/`fallback_hits`; `ParseResult.raw_count`; `FetchResult.headers`; `PageDoc.page_kind` is `PageKind`; `WebsiteProfile.enrich_mode`; `GridOptions` ranges (saturation 1..200); `JobSpec.country_code`; `Progress.cells_truncated` and counter defaults; `Job.area`; new `JobCounts`, `CellRecord`, `ScoreProfile`, `MailCheck`, `LeadFilter`/`PageRequest`/`Page` (final), `BreakerRecord`, `CanaryRun`, `DriftSample`, `BlockEvent`, `QueueStats`, `JobSignal`, `ExportFile`, `SweepResult`; `selection.ranked_contacts`/`best_contact`.
- Ports: `TaskQueue.enqueue(delay_s)`, `TaskQueue.stats`; new `BrowserLifecycle`, `JobSignals`, `GeocodeCache`, `MailCheckApplier`, `WebsiteClassifier`, `ScoreRepo`, `ScoreProfileRepo`, `HealthRepo`, `ExportRepo`, `MaintenanceRepo`; `PlaceParser` `source` keyword; `GridPlanner.can_split`; `Scorer.profile_names`/`with_custom`; `BusinessRepo.upsert(website_domain)`/`mark_detail_checked`; `JobRepo.set_status` replaced by `transition`, plus `prepare_resume`, `set_area`, `list_cells`, `get_counts`, `list_detail_candidates`, `finish_cell(truncated_reason)`, `list_unfinished` covers `PENDING`. Coverage pure functions `distance_from_center_m`, `is_in_area`.
- Errors: `GeocoderUnavailable`.
- Pipeline: limiter/breaker ownership, collector per mode, saturation rule from the spikes, split via `can_split` and truncation reasons, website reuse rule (mismatch, enrich mode, failure TTL), `MailCheckApplier`, `detect_tech`, custom score profiles, finish table.
- Settings: grouped by module; `fast_max_pages` 6 → 10; all accepted module settings added; `website_failure_ttl_s` replaces `website_cache_ttl_failed_s` / `website_error_ttl_s`; `maps_browser_mode` defaults to `headed_offscreen`; new `maps_fast_user_agent`, `crawl_respect_robots`.
