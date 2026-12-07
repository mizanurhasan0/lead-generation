# 02. Maps collection (`leadatlas.maps`)

Status: draft for implementation. Conforms to [01-contracts.md](01-contracts.md); where this file and 01 disagree, 01 wins and the gap is listed in section 15.

Module path: `backend/src/leadatlas/maps/`. It implements the ports `PlaceParser`, `PlaceCollector` (three classes, one per `CollectMode`) and `DetailEnricher`. It imports `leadatlas.domain` only and receives `Clock`, `Rng`, `RateLimiter`, `ProxyPool` through constructors.

## 0. Ground rules, spikes, notation

**Hard rules for this module**

1. Clean room. Everything below is our own design. Index positions are facts about Google's data taken from the research notes.
2. Never solve, click through, or retry around a CAPTCHA or bot challenge. Detect, stop the target, return a `BlockSignal`.
3. No user-agent editing and no fingerprint patching. The browser is the installed Google Chrome (`channel="chrome"`) with its own defaults. No `user_agent=` context option, no stealth plugin, no init script that alters `navigator`.
4. Business data only. Owner slots, reviewer data, and review text are never read (section 1.5).
5. Unknown is `None`. Every "is it there" test uses `is None`, never truthiness, so `0`, `""` handling is explicit and a legitimate `review_count == 0` survives.
6. Remote conditions are returned as data. The only exception raised for a remote condition is `FormatChanged`.
7. No direct `asyncio.sleep`, `time.*`, `datetime.now`, or `random.*`. Use `Clock` and `Rng`.

**Phase 0 spikes this spec depends on.** Each ends with an ADR and fixtures (section 11).

| Spike | Question | Decides |
|---|---|---|
| S1 | Does the fast search endpoint answer a plain `httpx` client with an honest user agent? What is the exact `pb` template, the empty-result shape, and the behaviour past the cap? Does the preview-place endpoint answer, and with which inputs? | Sections 3, 6; `maps_fast_transport` |
| S2 | While the result feed scrolls in real Chrome, do later batches arrive as network responses that carry business arrays? What do the search-state and place-state blobs look like? Consent page structure. | Section 4 branch N or D; leaf shapes marked UNVERIFIED in sections 1 and 2 |
| S3 | Does Chrome driven by Playwright in headless mode get the "limited view"? Does headed off-screen avoid it? | Section 9; `maps_browser_mode` |

**Notation.** `B` is one business array. A path `178.0.0` means `B[178][0][0]`. A path prefixed `R:` is relative to the payload root. Provenance tags: **G** = research note 01, **H** = research note 03. "UNVERIFIED — spike Sx" marks a fact about Google that the notes do not establish; the implementer codes the stated default and the spike confirms or corrects it. Names like `maps_scroll_time_cap_s` are tunables listed in section 15.

## 1. Path table

### 1.1 Types (`parser_types.py`)

```python
class Anchor(StrEnum):       BUSINESS, ROOT
class PayloadKind(StrEnum):  SEARCH, PLACE

@dataclass(frozen=True, slots=True)
class Candidate:
    path: tuple[int, ...]
    anchor: Anchor = Anchor.BUSINESS
    scan: bool = False            # True: first valid string in the subtree at `path`
    kinds: frozenset[PayloadKind] = ALL_KINDS
    note: str = ""                # provenance, e.g. "G", "H", "pre-2025-11"

@dataclass(frozen=True, slots=True)
class RecordCtx:
    business: list[object]
    root: object | None           # payload root; None when unknown
    kind: PayloadKind
    name: str | None              # resolved before other fields

@dataclass(frozen=True, slots=True)
class FieldRule[T]:
    field: str                    # dotted Place field, e.g. "address.city"
    candidates: tuple[Candidate, ...]          # ordered; index 0 is primary
    normalize: Callable[[object, RecordCtx], T | None]   # wrong type -> None, never raises
    validate: Callable[[T], bool]              # canary; False means "implausible"
    dense: bool = False           # expected on nearly every record (drives field_dead)
    derive: Callable[[dict[str, object]], T | None] | None = None   # from already-resolved fields

def dig(node: object, path: tuple[int, ...]) -> object | Missing   # null-safe, list-only, no negative indexes
```

The table itself is data only: `PATH_TABLE: tuple[FieldRule[Any], ...]` in `paths.py`. No index literal appears anywhere else in the module (enforced by a test that greps for `B[` style subscripts outside `paths.py`).

### 1.2 Resolution algorithm (per record, per rule)

1. For `i, cand` in `enumerate(rule.candidates)`, skipping candidates whose `kinds` excludes the payload kind:
   1. `raw = dig(anchor_node, cand.path)`. Missing or `None`: next candidate.
   2. If `cand.scan`: walk the subtree pre-order (depth ≤ 6, ≤ 400 nodes) and take the first string for which `normalize` then `validate` succeed. None found: next candidate.
   3. Else `value = rule.normalize(raw, ctx)`. If `value is None` or `not rule.validate(value)`: `rejected += 1`, next candidate.
   4. Winner. If `i > 0`: `fallback_hits[rule.field] += 1`. Return `value`.
2. No winner and `rule.derive` is set: return `derive(resolved)`. A derived value is never counted as a fallback hit.
3. No winner: if `rejected > 0`, increment the canary counter for the field (becomes warning `canary:<field>:<n>`). Return `None`.

`ParseResult.fallback_hits` holds only fields with a count ≥ 1. Two pseudo-fields are also counted: `_locator` (the primary record locator failed and the generic walk was used, section 2.3) and `_record` (a record was recognised by the secondary detection rule, section 2.4). A rising count on any key is the early-warning signal for layout drift; `canary:*` warnings are the late one.

### 1.3 Canary validators (`validators.py`)

All are pure predicates. `bool` is never accepted as a number. Regexes are anchored and applied only after a length check.

| Validator | Rule |
|---|---|
| `rating_ok` | `int` or `float`, `0 <= x <= 5`; normalizer rounds to 1 decimal |
| `review_count_ok` | `int`, `0 <= x <= 50_000_000` |
| `lat_ok` / `lng_ok` | float in `-90..90` / `-180..180`; the pair `(0.0, 0.0)` is rejected; both must pass or `location` is `None` |
| `country_ok` | `^[A-Z]{2}$` after upper-casing |
| `cid_ok` | `^[1-9][0-9]{0,19}$` and integer value `< 2**64` |
| `data_id_ok` | `^0x[0-9a-f]{1,16}:0x[0-9a-f]{1,16}$` after lower-casing (H observed 16 hex digits per half; shorter halves are tolerated, UNVERIFIED — spike S2) |
| `place_id_ok` | `^ChIJ[A-Za-z0-9_-]{10,250}$` |
| `postal_ok` | 2..12 chars, `^[A-Za-z0-9][A-Za-z0-9 -]*[A-Za-z0-9]$` |
| `phone_like` | ≤ 40 chars, 5..20 digits, at most 4 letters (allows "ext") |
| `public_http_url` | absolute `http`/`https`, ≤ 2,048 chars, host has a dot, no userinfo, host not Google-owned (section 2.6) |
| `plus_code_ok` | ≤ 80 chars, `^[23456789CFGHJMPQRVWX]{4,8}\+[23456789CFGHJMPQRVWX]{2,3}( .{1,60})?$` |
| `tz_ok` | `UTC` or `^[A-Za-z_]+(/[A-Za-z0-9_+-]+){1,2}$` |
| `hours_ok` | 1..7 days; every slot ≤ 40 chars and either contains a digit or casefolds to `closed` / `open 24 hours` |
| `text_ok(max)` | non-empty after trim, ≤ `max` chars, contains no control characters |

### 1.4 The table

"Dense" fields feed the `field_dead` check (section 2.8). Text normalizer `text(n)`: must be `str`; NFC; collapse whitespace; trim; reject if longer than `n` (except `description`, which truncates to `n`).

| Field | Candidates, primary first | Normalizer | Validator | Dense |
|---|---|---|---|---|
| `name` | `11` (G, H) | `text(300)` | `text_ok` | yes |
| `ids.data_id` | `10` (G, H) | lower-case | `data_id_ok` | yes |
| `ids.place_id` | `78` (G, H) | trim | `place_id_ok` | yes |
| `ids.cid` | derived from `data_id` (S1: search records carry no decimal CID); `R:25.3.0.13.0.0.1` (G, `PLACE` only, untested) is a cross-check | digits of `str` or `int` | `cid_ok` | no |
| `location` | lat `9.2`, lng `9.3` (G, H), resolved as a pair | float pair | `lat_ok`, `lng_ok` | yes |
| `address.full` | `18` (G, H) → `39` (H) → join of `2.0`, `2.1` with ", " (H) | `text(500)`; strip a leading `"<name>, "` | `text_ok`, not equal to `name` | no |
| `address.street` | `183.1.1` (G) → `82.1` (H) | `text(200)` | `text_ok` | no |
| `address.city` | `183.1.3` (G) → `82.3` (S1) | `text(120)` | `text_ok` | no |
| `address.postal_code` | `183.1.4` (G, H) | `text(16)` | `postal_ok` | no |
| `address.region` | `183.1.5` (G, H) | `text(120)` | `text_ok` | no |
| `address.country_code` | `183.1.6` (G) → `243` (H) | upper-case | `country_ok` | no |
| `phone_raw` | `178.0.0` (G, H) → `178.0.5.0` (H, tel URI, strip `tel:`) → `178.0.3` (H, digits) | `text(40)` | `phone_like` | no |
| `website_url` | `7.0` (G, H) → `7.1` (H, bare domain, becomes `http://<domain>/`) | `unwrap_url` (section 2.6) | `public_http_url` | no |
| `primary_category` | `13.0` (G, H) | `text(100)` | `text_ok` | yes |
| `categories` | `13` (G, H) | list of `text(100)`, de-duplicated in order, max 20 | all `text_ok` | yes |
| `rating` | `4.7` (G, H) | number to float | `rating_ok` | no |
| `review_count` | `4.8` (G, H) → `4.3.1` (H, display text; drop every non-digit, then int) | int | `review_count_ok` | no |
| `price_level` | `4.2` (G, H) | `text(32)` | `text_ok` | no |
| `hours` | `203.0` (G, H) | `hours` (section 2.7) | `hours_ok` | no |
| `status_text` | `203.1.4.0` (H, full) → `203.1.8.0` (H, short) | `text(160)` | `text_ok`, has a letter | no |
| `plus_code` | scan `183.1.1` (S1: only a plus code standing in for a missing street) | `text(80)` | `plus_code_ok` | no |
| `timezone` | `30` (G, H) | trim | `tz_ok` | no |
| `description` | `32.1.1` (G) | `text(2000)`, truncating | `text_ok` | no |
| `reservation_url` | `46.0.0` (H) → scan `46` (G) | `unwrap_url` | `public_http_url` | no |
| `order_url` | scan `75.0` (G gives `75.0.x.2`, H gives `75.0`; exact leaf UNVERIFIED — spike S2) | `unwrap_url` | `public_http_url` | no |
| `menu_url` | scan `38` (G; always null in S1 captures, kept until a fixture disproves it) | `unwrap_url` | `public_http_url` | no |
| `thumbnail_url` | `37.0.0.6.0` (H) | trim | absolute `https`, ≤ 2,048 chars (Google hosts allowed) | no |
| `attributes` | `100.1` (G, H) | `attributes` (below) | ≤ 40 groups | no |
| `maps_url` | derived only | see below | `public`-style https URL on `www.google.com` | no |

**Where the notes differ, and why the order is what it is**

- Slot `10` is called "data_id" by G and "CID" by H. Its content is the hex pair, so it is our `ids.data_id`. Our `ids.cid` is the decimal form.
- `ids.cid` derivation: `int(data_id.split(":")[1], 16)` as a decimal string (S1, verified on one record; 01 §3.2). If a place-page path value and the derived value disagree, `cid` is `None` and warning `canary:ids.cid_mismatch:<n>` is emitted (ambiguous means nothing).
- Street, city, country: G's `183.1.*` block is primary because both notes independently confirm that block (H uses it for postcode and province). `82.1`, `82.3`, `243` are fallbacks. `166` is "City, Region, Country" (S1), not a bare city, so it is not a city candidate. Validators make the order safe: a country name at `183.1.6` fails `country_ok` and the fallback wins.
- Paths removed after the S1 field table proved them dead: `34.1` (hours), `34.4.4` and `88.0` (status; `88.0` is an editorial highlight), `183.2.2.0` (plus code), `171.0` (thumbnail).
- `address.full`: both notes read `18`; H also reads `39`. Which one carries the business-name prefix is UNVERIFIED — spike S2, hence the prefix-stripping normalizer.
- `reservation_url`, `thumbnail_url`: H names an exact leaf, G names a list. The exact leaf is primary; a bounded scan of G's list is the fallback.
- `hours`: both agree on `203.0` (7 days in full view, today only in the limited view).

**`attributes` normalizer.** Input is a list of groups. Group name is `g[1]`, options are `g[2]`; option name is `o[1]`; an option is enabled when `o[2][0] == 1` (H). Shape UNVERIFIED — spike S2. Groups or options that do not match are skipped. Output maps group name to the tuple of enabled option names. Caps: 40 groups, 60 options per group, 80 chars per name. A group with no enabled option is omitted.

**`maps_url` derivation.** `https://www.google.com/maps/place/?q=place_id:<place_id>` when `place_id` is known, else `https://www.google.com/maps?cid=<cid>`, else `None` (UNVERIFIED — spike S1 opens three synthesized links and checks the listing). `BrowserCollector` replaces it with the harvested listing link when it has one.

### 1.5 Slots deliberately not parsed

| Slot | Content | Reason |
|---|---|---|
| `57`, `157` | owner name, id, photo | Personal data. Hard rule; a test asserts no rule references them |
| `175.9`, `142` | inline reviews, review snippet | Review text is out of scope in v1 |
| `175.3`, `4.9.0` | per-star counts, price histogram | No `Place` field |
| `84.0` | popular times | No `Place` field; empty in practice |
| `89`, `76`, `110`, `245.0` | knowledge-graph id, category codes, language, admin regions | No `Place` field (request C7 rejected for Phase 1) |

## 2. PlaceParser (`parser.py`, `parser_payload.py`, `parser_normalize.py`, `parser_shapes.py`)

### 2.1 Shape

```python
class GooglePlaceParser:                     # implements domain.ports.PlaceParser
    def __init__(self, clock: Clock, table: Sequence[FieldRule[Any]] = PATH_TABLE,
                 limits: ParserLimits = ParserLimits()) -> None
    def parse_search(self, raw: str) -> ParseResult
    def parse_place(self, raw: str) -> ParseResult      # 0 or 1 place
```

Pure: no I/O, no globals mutated, deterministic for a fixed clock. `fetched_at` is `clock.now()` read once per call. Both methods take `*, source: PlaceSource | None = None` (01 §4.2); a given `source` is stamped on every place. Defaults when `None`: `parse_place` stamps `PLACE_STATE`; `parse_search` stamps `FAST_SEARCH`.

### 2.2 Envelope handling and the anti-JSON prefix

Input `raw` may be any of: (E1) a prefixed payload, (E2) the JSON-serialized `APP_INITIALIZATION_STATE`, (E3) an already-stripped payload.

1. Size guard: `len(raw) > maps_max_payload_chars` (8,000,000) raises `FormatChanged("payload_too_large")`.
2. Strip a leading BOM and whitespace. Empty text raises `FormatChanged("empty_payload")`.
3. If the text starts with `)]}'`: drop everything up to and including the first newline. If there is no newline, drop exactly those four characters.
4. If the text now starts with `[` or `{`: decode with `JSONDecoder.raw_decode` so trailing bytes are tolerated; more than 16 non-whitespace trailing characters adds warning `trailing_data`. Anything else (for example `<`) raises `FormatChanged("not_json")`. `JSONDecodeError` and `RecursionError` raise `FormatChanged("bad_json")`.
5. Nested envelope: if the decoded root contains embedded prefixed strings (strings longer than 1,000 chars starting with `)]}'`, found by a walk with depth ≤ 20 and a 200,000-node budget, figures from H), choose one and repeat steps 3 and 4 on it, at most 2 levels deep:
   - `parse_place`: `root[3][6]`, then `root[3][5]` (G), then the longest embedded string (H; counts `_locator`).
   - `parse_search`: the longest embedded string (H).
   This one rule covers the whole-state form and any wrapper object whose member holds the payload (wrapper form UNVERIFIED — spike S2).

### 2.3 Locating business arrays

| Source | Primary locator | Fallback |
|---|---|---|
| (a) Fast-search response, search state, scroll XHR (one layout, S2) | `root[64]` is a list; for each entry, `entry[1]` is `B`. Entries without a valid `data_id` (sponsored `/aclk` items) are skipped. `root[64]` null = empty page. `raw_count` = entries that are not sponsored | Legacy `root[0][1][1:]` with `item[14]` (pb without block 34), then generic walk; `_locator` += 1 |
| (b) Unknown wrapper | Generic walk (tests every list node) | none |
| (c) Place-page state blob | `root[6]` is `B` (G) | Generic walk, first hit in document order; `_locator` += 1 |

`parse_search` tries (a) first, then the legacy container, then the walk. S2 confirmed that the embedded state (`APP_INITIALIZATION_STATE[3].tg[2]`), the preload response and every scroll XHR share layout (a).

**Generic walk.** Iterative (explicit stack, no recursion), pre-order, depth ≤ 40, budget 1,500,000 nodes. A node that passes record detection is collected and **not descended into**, so related places nested inside a record are never emitted. Budget exhausted adds warning `walk_budget_exhausted`. At most 500 records per payload; more adds `truncated:records`.

### 2.4 Record detection

- Primary rule (H): a list with length > 10 whose slot `10` is a string passing `data_id_ok`.
- Secondary rule (drift guard): a list with length > 78 whose slot `78` passes `place_id_ok` and slot `11` is a non-empty string. Each such record counts `_record` += 1.

### 2.5 Building a `Place`

1. Resolve `name`, then the three ids, then every other rule in table order, each inside its own guard: an unexpected exception in one rule yields `None` for that field and counts `rule_error:<field>`; an exception outside a rule drops the record and counts `record_error`. One bad record never aborts the payload.
2. Drop the record if `name` is `None` (`record_dropped:no_name`) or `PlaceIds.dedup_key()` is `None` (`record_dropped:no_id`).
3. Within one payload, the first record per dedup key wins (`duplicate:<n>`).
4. Construct `Address`, `PlaceIds`, `Place`. A Pydantic validation error drops the record as `record_error` (it means a validator here is weaker than the model).

### 2.6 Website unwrapping (`unwrap_url`)

1. Input must be `str`; trim; reject if longer than 2,048 chars.
2. If the value is a Google redirect, that is, it starts with `/url?`, or its host is a Google host and its path is `/url`: take query parameter `q` (G), else `url`; decode once.
3. A value with no scheme that looks like `host.tld[/path]` gets `http://` prepended.
4. Require scheme `http` or `https`, a host containing a dot, and no userinfo. Lower-case scheme and host only; keep path, query, fragment as given.
5. Reject (return `None`) when the host's registrable domain is Google-owned or an ad host: `google.<any tld>`, `googleusercontent.com`, `gstatic.com`, `googleadservices.com`, `doubleclick.net`, `goo.gl`; also any path starting `/aclk`. Suffix matching on registrable domain, never substring.

No tracking-parameter stripping here; canonicalisation belongs to `enrich`.

### 2.7 Hours normalization

Output: `dict[Weekday, tuple[str, ...]]`, raw slot text per day. A missing key means "unknown for that day"; a closed day is `("Closed",)`. Exact entry layout at `203.0` is UNVERIFIED — spike S2, so the normalizer is shape-tolerant:

1. Input must be a list with 1..14 entries, else `None`.
2. For each entry that is a list: the day is the first string among its first 3 elements that casefolds to an English weekday name. No day: skip the entry.
3. Slots are the first element of the entry that is a list. Each slot is a string, or a list whose first element is a string. Trim; replace U+00A0, U+202F, U+2009 with a plain space; keep dashes as given. Drop empty slots; keep at most 6 per day.
4. First entry per weekday wins. Zero days gives `None`.
5. The result must pass `hours_ok`, else the field is `None` and the canary counts. This stops review prose or status text from being stored as hours.

Weekday names are English because requests pin `hl=en` (section 4.1). With another language the field resolves to `None` rather than a guess.

### 2.8 `FormatChanged` versus warnings

| Condition | Result |
|---|---|
| Too large, empty, not JSON, undecodable (section 2.2) | raise `FormatChanged` |
| Decoded, zero records, payload ≥ 100,000 chars | raise `FormatChanged("no_records_in_large_payload")` (H: a real search state is ~890 KB, a place state ~324 KB, an empty homepage state ~32 KB) |
| Decoded, ≥ 3 records detected, every one dropped for `no_name` or `no_id` | raise `FormatChanged("all_records_unusable")` |
| Decoded, zero records, payload < 100,000 chars | empty `ParseResult`, warning `no_records` |
| Some records dropped | places returned, `record_dropped:*` warnings |
| ≥ 5 places parsed and a dense field is `None` on all of them | places returned, warning `field_dead:<field>` |
| Value present but implausible on every candidate path | field `None`, warning `canary:<field>:<n>` |

Collectors never pass HTML to the parser: block classification (section 8) runs first, so `FormatChanged("not_json")` means a real format change.

### 2.9 Size guards

| Guard | Limit |
|---|---|
| Raw payload | 8,000,000 chars |
| Embedded-string search | depth 20, 200,000 nodes |
| Record walk | depth 40, 1,500,000 nodes, 500 records |
| Subtree scan for one field | depth 6, 400 nodes |
| Any string before a regex | the cap given by its normalizer; longer is rejected, not truncated |
| Categories / attribute groups / options / slots per day | 20 / 40 / 60 / 6 |

### 2.10 Warning vocabulary

`ParseResult.warnings` is a sorted tuple of machine-readable codes, each at most once, counts aggregated: `raw_count:<n>` (always present for `parse_search`, see request C3), `no_records`, `record_dropped:no_name:<n>`, `record_dropped:no_id:<n>`, `record_error:<n>`, `rule_error:<field>:<n>`, `duplicate:<n>`, `canary:<field>:<n>`, `field_dead:<field>`, `truncated:records`, `walk_budget_exhausted`, `trailing_data`. Warnings never contain scraped text.

## 3. FastCollector (`fast.py`, `pb.py`, `transport.py`) — `CollectMode.FAST`

### 3.1 Request

`GET https://www.google.com/search` (S1; the host is one constant in `urls.py`).

| Param | Value |
|---|---|
| `tbm` | `map` |
| `authuser` | `0` |
| `hl` | effective language (section 4.1) |
| `gl` | `query.country_code` lower-cased, omitted when `None` (S1: no effect observed) |
| `q` | `query.keyword` |
| `pb` | built by `SearchPb` |

```python
@dataclass(frozen=True, slots=True)
class SearchPb:
    center: GeoPoint
    zoom: int                 # 1..21, from query.cell.zoom
    page_size: int            # settings.fast_page_size (20)
    offset: int               # page_index * page_size
    language: str
    viewport_px: tuple[int, int] = (1024, 768)
    def render(self) -> str
```

`pb` is a `!`-delimited positional string. `render()` fills the named slots of one pinned template `SEARCH_PB_TEMPLATE` recorded in spike S1 from our own Chrome session (ADR-0001): camera distance `4m8!1m3!1d<m>`, `!2d<lng>`, `!3d<lat>`, viewport `!3m2!1i1024!2i768`, `!4f13.1`, page size `!7i<page_size>`, offset `!8i<offset>` (omitted for page 0), and the constant flag blocks; blocks 24 (field mask, required) and 34 (selects the `root[64]` layout) are kept, the session blocks 22 and 50 are omitted. The distance is computed (S1, reproduces the browser exactly): `distance_m = 27567.545 / cos(radians(30.2672)) * cos(radians(lat)) * 2 ** (14 - zoom)`. Block 12's experiment flags drift between sessions, so the canary (06 B5) guards the template.

### 3.2 Transport

`FastCollector` talks to a small internal protocol so the same logic runs over two transports:

```python
class TransportResponse:  status: int; final_url: str; content_type: str | None; body: str; location: str | None
class GoogleTransport(Protocol):
    async def get(self, url: str, params: Mapping[str, str], *, timeout_s: float) -> TransportResponse   # raises TransportError(kind="timeout"|"connect")
```

| Transport | How | Notes |
|---|---|---|
| `HttpxTransport` | `httpx.AsyncClient`, ordinary browser headers and the User-Agent of the installed Chrome (`maps_fast_user_agent`, D:S4; never a HeadlessChrome UA, no TLS impersonation), no cookies (fresh jar per request), no attestation headers, `follow_redirects=False`, at most 2 manual same-site hops | S1: 25/25 requests answered with full data. The `python-httpx` UA gets the limited view, hence the Chrome UA |
| `InPageTransport` | `fetch(url, {credentials: "include"})` evaluated inside a real-Chrome page already on `https://www.google.com/maps?hl=en` (consent handled once), aborted after the timeout, body capped at 8,000,000 chars | Same origin, real browser headers and TLS, nothing altered |

`maps_fast_transport` is `httpx`, `in_page`, or `auto` (default: try `httpx`; switch to `in_page` for the process lifetime after the first `HTTP_403`, `BOT_WALL`, or `CONSENT_WALL` from `httpx`). With `maps_fast_enabled=false`, `FastCollector.disabled_reason` returns `"disabled"`; `FAST` mode returns an empty result with warning `fast:disabled` and block `BOT_WALL`, and `HYBRID` goes straight to the browser (section 5).

### 3.3 Algorithm

1. `seen = {}`; `page = 0`. Acquire a proxy with `ProxyPool.acquire(scope=query.cell.id)`.
2. For `page > 0`, `await rate_limiter.acquire("google.search")` (the orchestrator already acquired for page 0; request C5).
3. Send the request with `offset = page * fast_page_size`. On `TransportError` or status 5xx: retry up to 2 times, waiting 2 s then 4 s (±25% from `Rng`), re-acquiring the limiter each time. Still failing: stop with a block (section 8.3).
4. Classify the response (section 8.1). A block kind stops the loop.
5. `result = parser.parse_search(body)`; re-stamp `source=FAST_SEARCH`; add places whose dedup key is new.
6. On page 0 with zero records, run the empty check (section 8.4).
7. Apply stop rules in this order; otherwise `page += 1` and go to 2.

| # | Stop rule | Cause | Natural end |
|---|---|---|---|
| 1 | Block classified | `BLOCK` | n/a |
| 2 | `query.max_results` is set and `len(seen) >= max_results` | `MAX_RESULTS` | no |
| 3 | `raw_count == 0` (`root[64]` null) | `EMPTY_PAGE` | yes |
| 4 | `raw_count < fast_page_size` | `SHORT_PAGE` | yes |
| 5 | No new dedup key on this page | `NO_NEW` | yes |
| 6 | `page + 1 == fast_max_pages` (10, i.e. 200 results) | `PAGE_CAP` | no |

Past the end Google answers a short page, then 200 with `root[64]` null (S1: Austin "coffee shop" ended at 145). Timeouts: connect 5 s, whole request `maps_fast_timeout_s` (15 s). `pages_fetched` counts responses that reached step 5. Places are never trimmed to `max_results` and never filtered by distance.

### 3.4 Saturation (`saturation.py`, shared with the browser collector)

Rule of 01 §6 step 2 (D:S1). Google's per-search cap is not exact (S1 observed 145 in Austin, at least 140 in Dhaka; research notes saw about 120) and the list ends with an ordinary short page at the cap, so a natural end proves exhaustion only below the threshold.

```python
def is_saturated(*, unique: int, in_cell: int, cause: StopCause, threshold: int, min_in_cell: int) -> bool:
    if cause in {BLOCK, MAX_RESULTS, CANCELLED}: return False
    capped = (cause is PAGE_CAP
              or (cause in {TIME_CAP, ITERATION_CAP} and unique >= threshold // 2)
              or unique >= threshold)          # natural end at or above the threshold
    return capped and in_cell >= min_in_cell
```

- `unique` counts every distinct place Google returned for the search, inside the cell or not, because the cap applies to the search.
- `in_cell` counts places whose `location` is inside `query.cell.bbox` (`BBox.contains`; `None` location counts as outside).
- `threshold` is `query.saturation_threshold` (default 100, from `GridOptions`), `min_in_cell` is `maps_saturation_min_in_cell` (1). A capped search with nothing inside the cell (open sea next to a city) is **not** saturated; it adds warning `saturation_suppressed:outside_cell`.

### 3.5 Radius and cell handling

The collector searches at `cell.center` with `cell.zoom` and returns everything Google sends. Google treats the viewport as a hint, so out-of-cell places are normal. Clipping, `distance_m`, and `in_area` belong to `coverage` and `jobs`. The collector uses the cell bbox only for the saturation guard above.

## 4. BrowserCollector (`browser_collector.py`, `browser.py`, `scroll.py`, `page_scripts.py`) — `CollectMode.DETAILED`

### 4.1 Navigation

`https://www.google.com/maps/search/<quote(keyword, safe="")>/@<lat>,<lng>,<zoom>z?hl=en[&gl=<cc>]`, coordinates with 7 decimals, no coordinate jitter. Always a direct `page.goto(url, wait_until="domcontentloaded", timeout=maps_nav_timeout_s)` (30 s); never type into the search box and never navigate in-page (in-page navigation leaves the homepage state, H).

**Effective language.** `hl` is `en` whenever `maps_force_hl_en` is true (default), in all three components, because the end marker, weekday names, and markers are English-keyed. If `query.language != "en"`, the result carries warning `language_forced:en`. With the setting off, `hl=query.language`, the end-marker rule is disabled, and `hours` resolves to `None`.

### 4.2 Flow

1. Get a context from `BrowserManager` and open a new page. In branch N, register the response listener before `goto`.
2. Navigate. A navigation timeout is retried once, then becomes a block (section 8.3).
3. Classify the page (section 8.2). A block stops here.
4. Run `ConsentHandler.handle(page)` (section 7). `DISMISSED`: if the URL is not under `/maps/search/`, `goto` the search URL again (at most once). `WALL`: stop with `CONSENT_WALL`.
5. Poll every 150 ms for up to `maps_feed_wait_s` (15 s) for the first of: `div[role="feed"]` exists; the URL contains `/maps/place/` (single-result redirect, G); a block marker appears (checked every 1 s).
6. Single-result redirect: read the place state (section 4.5), `parse_place`, return that one place with `saturated=False`.
7. Neither feed nor redirect: zero-result classification (section 8.4).
8. Feed present: read the search state once and `parse_search` it (`source=SEARCH_STATE`). It holds the first 20 records (S2). If it yields no record while the feed shows cards (anemic state), reload the same immutable search URL once; the reload counter is per `collect` call and keyed on the URL we built, never on `page.url`.
9. Scroll (section 4.3) while gathering data through branch N or branch D (section 4.4).
10. Compute `saturated` (section 3.4), run the limited-view check (section 9), close the page in `finally`, release the context.

### 4.3 Scrolling and end-of-list rules

One in-page call per iteration sets the feed's `scrollTop` to its `scrollHeight` and returns `{height, cards, end_marker, url}`. `cards` is the count of `a[href*="/maps/place/"]` inside the feed. Selectors use only `role`, `href`, and `aria-*`; no obfuscated class names.

1. Before each iteration check, in order: cancellation, `maps_collect_budget_s`, `maps_scroll_time_cap_s` (60 s, measured from the first scroll), iteration count ≥ `maps_scroll_max_iterations` (40).
2. Scroll. Then poll every 250 ms, up to `maps_scroll_settle_ms` (2,500 ms), until `height` or `cards` grows.
3. `end_marker` is true when the text of the feed's last two children contains "reached the end" (case-insensitive; exact wording UNVERIFIED — spike S2). Stop with `END_MARKER`.
4. If neither `height` nor `cards` grew: `unchanged += 1` and wait an extra back-off (500 ms growing ×1.5, cap 2 s). Otherwise `unchanged = 0`. Stop with `UNCHANGED` when `unchanged >= maps_scroll_unchanged_limit` (3).
5. Branch N only: stop with `NO_NEW` after 3 consecutive captured batches that each add fewer than 2 new places (H).
6. Stop with `MAX_RESULTS` when the budget in `query.max_results` is met.
7. A block marker in the returned `url` or a blocked captured response stops with `BLOCK`.
8. `cards == 0` after 3 iterations with the feed present stops with block `EMPTY_ANOMALY`, detail `feed_without_cards` (H's "broken" case: consent wall or selector rot).

| Stop cause | Natural end | Notes |
|---|---|---|
| `END_MARKER`, `UNCHANGED`, `NO_NEW` | yes | Still saturated when `unique >= threshold` |
| `TIME_CAP`, `ITERATION_CAP` | no | Saturated when `unique >= threshold // 2`, else warning `incomplete:scroll_cap` |
| `MAX_RESULTS`, `BLOCK`, `CANCELLED` | no | Never saturated |

### 4.4 How place data is obtained

The notes disagree: H's code found no business records in scroll-time network traffic, while its reviewer believes paginated `/search?tbm=map` responses exist. **Spike S2 decides; both branches are implemented behind `maps_scroll_data_source` (`network` or `links`).**

**Branch N — network capture (if S2 confirms).**
1. Before `goto`, attach `page.on("response")`. A response matches when the host is `www.google.com` or `maps.google.com`, the path is `/search`, and the query has `tbm=map`.
2. The handler never raises and never parses. It records `(status, url)` and schedules a body read (`response.text()`, capped at 8,000,000 chars) into a queue. A body that cannot be read adds warning `xhr_body_unavailable`.
3. After every scroll iteration the collector drains the queue: classify (section 8.1), then `parse_search(body, source=SEARCH_XHR)`, merge by dedup key. `pages_fetched` counts parsed responses plus 1 for the state blob.
4. Before finishing, wait up to 3 s for in-flight matching requests.

**Branch D — link harvest (if S2 denies).**
1. After scrolling, collect `href` from `div[role="feed"] a[href*="/maps/place/"]` in DOM order, de-duplicated.
2. Parse each href with `urls.parse_place_href` (H): hex pair after `!1s` (our `data_id`), latitude and longitude after `!3d` and `!4d`, feature id after `!16s`, place id after `!19s`. Token layout UNVERIFIED — spike S2.
3. Skip links whose `data_id` or `place_id` is already covered by the state-blob records.
4. For each remaining link, with at most `maps_place_page_concurrency` (2) pages at once: `await rate_limiter.acquire("google.detail")`, open the link with `hl=en` forced, read the place state (section 4.5), `parse_place`, set `maps_url` to the cleaned link. A page that fails is retried once, then skipped with `place_page_failed:<n>`.
5. A block on any place page stops the harvest and is returned; places read so far are kept.
6. Links not read when `maps_collect_budget_s` (300 s) runs out add warning `incomplete:place_pages:<n>`.

### 4.5 Reading a state blob

In-page script `STATE_READER`: returns `null` until `window.APP_INITIALIZATION_STATE` contains, within depth 6, a string longer than 1,000 chars starting with `)]}'`; then returns `JSON.stringify` of the whole state (if serialization throws, the longest such string). The collector polls it every 200 ms for up to `maps_state_wait_s` (15 s), reloads once, and polls again (G uses 200 ms polling with one reload). All location logic stays in the parser (section 2.2). Still `null`: for a place page, skip the place; for the search page, continue with scrolling only.

### 4.6 Browser, context, and page lifecycle (`BrowserManager`)

| Item | Rule |
|---|---|
| Launch | Lazy, once: `playwright.chromium.launch(channel="chrome", headless=False, args=<per maps_browser_mode>)`. Never headless (ADR-0003). Missing Chrome, no display, or a `navigator.userAgent` containing `HeadlessChrome` raises `ConfigError` at first use |
| Context pool | `google_search_concurrency` contexts for search, `maps_place_page_concurrency` pages for place reads. Options: `locale="en-US"`, viewport 1280×900, optional per-context proxy from `ProxyPool`. Never `user_agent` |
| Context reuse | Kept for consent cookies; retired after `maps_context_max_uses` (50) searches or `maps_context_max_age_s` (1,800 s), or immediately after any block |
| Pages | One new page per search or place read; always closed in `finally` |
| Browser recycle | Closed and relaunched after `maps_browser_max_pages` (200) pages, when idle |
| Resource blocking | `context.route("**/*")`: abort when `resource_type` is `image`, `media`, or `font`; continue everything else (scripts, styles, XHR are required) |
| Shutdown | `await manager.aclose()` closes contexts, browser, and Playwright; registered by `bootstrap.py` |

Unit tests do not need Playwright: collectors depend on an internal `MapsPage` protocol (`goto`, `evaluate`, `url`, `content`, `on_response`, `close`) with a Playwright adapter and a scripted fake.

### 4.7 Cancellation

- The orchestrator cancels the task running `collect`. Every awaited step sits inside `try/finally` that closes the page and releases the context. `CancelledError` is never swallowed.
- `BrowserManager.abort_active()` closes all live contexts (called by `bootstrap` on job cancel). A collector that then sees Playwright's target-closed error returns what it has with warning `cancelled` and `saturated=False`.
- No Chrome process may outlive `aclose()`; a test asserts the process list is clean after cancellation.

## 5. HybridCollector (`hybrid.py`) — `CollectMode.HYBRID`

Constructed with a `FastCollector` and a `BrowserCollector`. The detail phase is run by the orchestrator, not here.

1. If `fast.disabled_reason` is set, or the local fast switch is open: return `browser.collect(query)` plus warning `fast:skipped:<reason>`.
2. `r = await fast.collect(query)`. If it raises `FormatChanged`: open the fast switch for 3,600 s, add `fast:format_changed`, and go to step 5. If the browser path then raises `FormatChanged` too, it propagates.
3. `r.block is None`: reset the failure counter, return `r`.
4. `r.block.kind` in `{CAPTCHA, UNUSUAL_TRAFFIC, HTTP_429}`: return `r` unchanged. These are refusals of our address, not of the transport; opening a browser against the same target would deepen the block. The breaker cools the target down.
5. Otherwise (`HTTP_403`, `BOT_WALL`, `CONSENT_WALL`, `EMPTY_ANOMALY`, `HTTP_5XX`, `TIMEOUT`, `CONNECTION`, or disabled): `failures += 1`; `await rate_limiter.acquire("google.search")`; `b = await browser.collect(query)`.
6. Merge: union by dedup key, the browser record wins on conflict. `pages_fetched` is the sum, `saturated = b.saturated`, `block = b.block`, warnings are `r.warnings + ("fast:fallback:<kind>",) + b.warnings`.
7. Fast switch: 3 consecutive counted failures (`maps_fast_off_after_failures`) open it for `maps_fast_off_s` (600 s). After that one probe search is allowed; success closes it, failure re-opens it. Counter and switch are guarded by one `asyncio.Lock`.

## 6. DetailEnricher (`detail.py`) — `GoogleDetailEnricher`

`enrich(place, needed)` fills only fields that are in `needed`, are in `{"phone_raw", "website_url", "hours"}`, and are currently `None` on `place`. If that set is empty it returns at once with no request.

### 6.1 Two strategies

| Strategy | Request | Cost | When |
|---|---|---|---|
| P: preview request | `GET /maps/preview/place` on `www.google.com` with `hl`, `gl`, and a `pb` built by `PreviewPb(data_id, center, place_id, feature_id, language)` (H). Sent through the same `GoogleTransport` as fast mode | One small request | Default |
| Q: place page | Open `place.maps_url` in a pooled browser page, read the state blob (section 4.5) | One page load, 2 to 4 s | Only when P is unavailable or switched off, and `maps_detail_allow_place_page` is true |

Strategy P facts that are UNVERIFIED (the preview request was not captured in Phase 0; a later spike closes them, and request C7 may return): the `pb` template (recorded from our own session, as in 3.1); whether the feature id (H's `!16s` token, which `Place` does not carry) is mandatory; whether the response carries the business array at `root[6]` like a place-page payload. A valid P response has a JSON content type and the `)]}'` prefix (H); anything else goes to block classification.

### 6.2 Algorithm

1. Wait `Rng.uniform(50, 150)` ms (`google_detail_jitter_ms`) via `Clock.sleep`.
2. Choose P unless its kill switch is open or `place` lacks `data_id` and `place_id`; else Q; else return unchanged.
3. Fetch with timeout `maps_detail_timeout_s` (10 s). Transport error or 5xx: up to 2 retries after 2 s and 4 s (H), re-acquiring `"google.detail"` each time.
4. Classify (section 8). A block returns `DetailResult(place, frozenset(), block)`.
5. Parse with `parser.parse_place`. This is positional and validated; there is no free-text regex pass over the body in v1. Zero places: strategy failure (6.4).
6. Identity check (6.3). Failure: nothing is filled, strategy failure.
7. Merge: for each wanted field, copy the candidate's value if it is not `None`. Never overwrite a non-null value; an existing `{}` for hours is "known empty" and is kept.
8. Return the merged place and `filled`. If `filled` is non-empty, set `source` to `DETAIL_RPC` (P) or `PLACE_STATE` (Q) and `fetched_at` to now; otherwise return `place` unchanged.

### 6.3 Corroboration: emit nothing when ambiguous

- The candidate must share at least one id with `place`: equal `data_id` (case-insensitive), equal `place_id`, or equal `cid`.
- If the two records have no id type in common: require equal names after NFKC, casefold, and whitespace collapse, **and** a distance of at most 150 m when both have a location. Otherwise reject.
- If the response contains more than one business array and `root[6]` is not one of them, the first array whose id matches is used; if none matches, reject. Never take "the first record" on faith.
- Every filled value has passed its path-table validator. A phone or URL that fails validation is not filled.
- A response that is valid and matches but simply lacks the wanted field is a **success** with `filled` empty. Optional fields must not trip any switch or breaker.

### 6.4 Kill switch (strategy P only)

- Counts consecutive **strategy failures**: valid transport but no parseable record, identity mismatch, or a non-JSON 200 body that is not a recognised block page.
- Block conditions (429, 403, CAPTCHA, unusual traffic, 5xx after retries) are **not** counted here. They are returned as `block` and counted once, by the shared circuit breaker. This avoids double counting.
- `maps_detail_kill_threshold` (3) consecutive failures open the switch for `maps_detail_kill_cooldown_s` (120 s). While open, `enrich` uses Q if allowed, else returns `place` unchanged with `block=None` and makes no request.
- After the cooldown exactly one probe call uses P. Success closes the switch and resets the counter; failure re-opens it with the cooldown doubled, capped at 960 s.
- Counter, state, and probe flag are updated under one `asyncio.Lock`. State is in memory; a restart starts closed.

## 7. Consent handler (`consent.py`)

```python
class ConsentOutcome(StrEnum):  NOT_PRESENT, DISMISSED, WALL
class ConsentHandler:
    async def handle(self, page: MapsPage) -> ConsentOutcome
```

**Detection (language-free).** A consent interstitial is present when the page host starts with `consent.` under a Google or YouTube domain, or the document contains a `form` whose `action` contains `consent.google`.

**Dismissal, in order. At most one click per call.**

1. **Form action.** Among forms whose action contains `consent.google`, pick the reject form by a non-text hook (a hidden input or attribute that distinguishes reject from accept; the hook is UNVERIFIED — spike S2, captured in at least 3 locales). If no hook is known, click the first button of the first such form (G's observed behaviour; order UNVERIFIED — spike S2).
2. **Label list.** Among `button`, `[role="button"]`, `input[type="submit"]`, click the first in DOM order whose text (NFKC, casefold, whitespace collapsed) equals a label below or contains one of its stems.
3. Nothing matched: `WALL`.

| Lang | Labels (stem in bold) |
|---|---|
| en | **reject** all, **decline** |
| de | alle **ablehnen** |
| fr | tout **refuser** |
| es | **rechazar** todo |
| it | **rifiuta** tutto |
| pt | **rejeitar** tudo, **recusar** tudo |
| nl | alles **afwijzen**, **weigeren** |
| pl | **odrzuć** wszystko |
| tr | tümünü **reddet** |
| bn | সব **প্রত্যাখ্যান** করুন |
| hi | सभी **अस्वीकार** करें |
| ar | **رفض** الكل |

The exact strings Google shows are UNVERIFIED — spike S2; the table is data in `consent.py` and is extended without code changes. The handler never clicks an accept control and never fills a field. There is no accept-word exclusion list (the Hindi reject stem contains the accept stem, so exclusion by substring would be wrong).

**After the click** wait up to 10 s for the page to leave the consent host. **`CONSENT_WALL`** is returned as a block when: no reject control was found; or the page is still on consent after 10 s; or consent appears a second time within the same `collect` call (loop guard); or, on an HTTP transport, the response redirects to a consent host or is HTML containing a `consent.google` form (an HTTP client never submits that form).

## 8. Block signals (`signals.py`)

All detection is pure: `classify_http(resp) -> BlockKind | None` and `classify_page(url, title, html_head) -> BlockKind | None`. Only the first 200,000 chars of a body are scanned. Text markers are applied **only to bodies that do not start with the anti-JSON prefix**, so business text can never look like a block.

### 8.1 HTTP responses (first match wins)

| # | Kind | Rule |
|---|---|---|
| 1 | `CAPTCHA` | Body contains any of `g-recaptcha`, `recaptcha/api.js`, `recaptcha/enterprise`, `id="captcha-form"`, whatever the status |
| 2 | `UNUSUAL_TRAFFIC` | Final URL or `Location` path starts with `/sorry/`, or body contains "unusual traffic" (case-insensitive) |
| 3 | `HTTP_429` | Status 429 |
| 4 | `HTTP_403` | Status 403 |
| 5 | `CONSENT_WALL` | Redirect to, or final host is, a consent host; or HTML with a `consent.google` form |
| 6 | `HTTP_5XX` | Status 500..599 after retries |
| 7 | `BOT_WALL` | Status 200 but the body is not a prefixed JSON payload (HTML, empty, or other text) and no rule above matched; also any other 4xx |
| 8 | none | Status 200 with a prefixed payload: hand to the parser |

Marker strings are a conservative superset; exact markup is UNVERIFIED and is confirmed only if a block page is met naturally during the spikes. We never provoke a block to capture one.

### 8.2 Browser pages

Same rules 1, 2, 5 applied to `page.url` and the first 200,000 chars of `page.content()`. Rules 3, 4, 6 use the main document response status. A blank document or one with no `APP_INITIALIZATION_STATE` after `maps_state_wait_s` is `EMPTY_ANOMALY` with detail `page_not_loaded`.

### 8.3 Transport failures

After retries, a timeout is returned as `BlockSignal(kind=TIMEOUT)` and a connection error as `BlockSignal(kind=CONNECTION)` (request C1 accepted).

### 8.4 Empty result: anomaly or genuinely empty

Applies to page 0 with zero records and no block marker.

| Observation | Verdict |
|---|---|
| Fast: body ≤ 20,000 chars, decodes, root is a list and `root[64]` is null (S1: about 1.8 KB, fixture `search_past_end_austin_offset200`) | Clean empty |
| Fast: body between 20,000 and 100,000 chars with zero records | `EMPTY_ANOMALY`, detail `unrecognised_empty_shape` |
| Fast: body ≥ 100,000 chars with zero records | Parser raises `FormatChanged` |
| Browser: Maps state readable, no feed, no place redirect within `maps_feed_wait_s` | Clean empty |
| Browser: feed present, zero cards after 3 scroll iterations | `EMPTY_ANOMALY`, detail `feed_without_cards` |

A clean empty is then checked by `EmptyGuard` (one per collector instance, state under an `asyncio.Lock`):

1. Any page 0 with ≥ 1 record: `streak = 0`. With ≥ 5 records, remember the query as `last_good` with its page-0 count.
2. Clean empty: `streak += 1`. While `streak` is not a multiple of `maps_empty_streak_limit` (5): accept as genuinely empty (`places=()`, `block=None`, warning `empty_cell`).
3. At each multiple of the limit, run one **control search**: acquire the limiter and re-issue page 0 of `last_good`.
   - Control returns at least `max(1, last_good_count // 2)` records: the empties are genuine; `streak = 0`.
   - Control returns fewer, or a block: the current cell gets the control's block if it has one, else `EMPTY_ANOMALY` with detail `control_failed`.
   - No `last_good` exists yet: accept, with warning `empty_streak_unverified`.

So a block that shows up as silent emptiness is caught within 5 cells, at a cost of one extra request per 5 empty cells, and open water is not reported as a block.

### 8.5 Returning signals

`BlockSignal(kind, target, detail, observed_at=clock.now())` is placed in `CollectResult.block` or `DetailResult.block`. `target` is the limiter key of the offending request (`google.search` or `google.detail`). `detail` is a short machine string (≤ 200 chars) and never contains page content. Places gathered before the block are always returned. Nothing in this section raises. On any block the collector calls `ProxyPool.report(proxy, ok=False)` and retires the browser context.

## 9. Headless "limited view"

**Symptom** (research note 02): a headless-identified Chrome gets no review counts and only today's hours.

**Detection** (`limited_view.py`, pure, run on every `CollectResult` batch and on canary results):

- `limited` when the batch has ≥ `maps_limited_view_min_batch` (10) places, **none** has `review_count`, and at least one has `rating` (a rating without a count is the signature).
- `suspected` when ≥ 10 places have neither rating nor count, or when every place that has `hours` has exactly one day.
- Fewer than 10 places: no verdict.

**Response**

1. Places are still returned; `review_count` stays `None` (unknown, never 0). Add warning `limited_view` or `limited_view_suspected`.
2. The browser is always headed (ADR-0003), so there is no mode switch; the warning is counted by drift accounting and the canary (06 B5) and surfaces as a health alert.
3. Never edit the user-agent string, in any mode.

**Modes of `maps_browser_mode` (S3, ADR-0003).** Headless Chrome gets the limited view (no review counts, today's hours only), so it is not offered.

| Mode | Launch | Note |
|---|---|---|
| `headed_offscreen` (default) | `headless=False`, args `--window-position=-2400,-2400 --window-size=1280,900` | Needs a display; on a server or in Docker a virtual display (Xvfb) |
| `headed` | `headless=False`, a visible window | Debugging only |

## 10. File layout and public exports

Every file stays under about 300 lines. A short `README.md` in the folder points to this spec.

| File | Responsibility |
|---|---|
| `__init__.py` | Public exports only |
| `tuning.py` | `MapsTuning` frozen dataclass: every `maps_*` value in section 15 with its default; built from settings in `bootstrap.py` |
| `paths.py` | `PATH_TABLE` (data only) |
| `parser_types.py` | `Anchor`, `PayloadKind`, `Candidate`, `RecordCtx`, `FieldRule`, `ParserLimits`, `dig` |
| `parser_resolve.py` | `resolve`: one path-table rule against one record (1.2), subtree scan included |
| `parser_validators.py` | Canary predicates and their regexes |
| `parser_normalize.py` | `text`, `unwrap_url`, category list, number coercion |
| `parser_shapes.py` | Hours and "about" attributes normalization |
| `parser_hosts.py` | Host checks for URLs found in Google payloads (2.6) |
| `parser_payload.py` | Prefix stripping, envelope unwrap, size guards, record detection, locators, generic walk |
| `parser_build.py` | Located business arrays into `Place` models (2.5) |
| `parser.py` | `GooglePlaceParser`, warning aggregation, `FormatChanged` decisions |
| `urls.py` | Search URL, place URL, `parse_place_href`, `maps_url` synthesis, host constants |
| `pb.py` | `SearchPb`, `PreviewPb`, templates recorded in S1 |
| `transport.py` | `GoogleTransport`, `TransportResponse`, `HttpxTransport`, `InPageTransport` |
| `signals.py` | `classify_http`, `classify_page`, `make_signal`, `EmptyGuard` |
| `saturation.py` | `StopCause`, `is_saturated` |
| `limited_view.py` | Limited-view detector |
| `fast.py` | `FastCollector` |
| `browser.py` | `BrowserManager`, `MapsPage` protocol, Playwright adapter, resource routing |
| `page_scripts.py` | In-page JavaScript snippets as constants: state reader, feed probe, scroll step, link harvest, consent probe |
| `consent.py` | `ConsentHandler`, label table |
| `scroll.py` | Scroll state machine (pure decisions) and its driver |
| `browser_collector.py` | `BrowserCollector`, branches N and D |
| `hybrid.py` | `HybridCollector`, fast switch |
| `detail.py` | `GoogleDetailEnricher`, kill switch, identity check, merge |

Public exports: `GooglePlaceParser`, `FastCollector`, `BrowserCollector`, `HybridCollector`, `GoogleDetailEnricher`, `BrowserManager`, `MapsTuning`, `PATH_TABLE`. Everything else is private to the package.

## 11. Fixtures (`backend/tests/fixtures/google/`)

| File | Contains | Captured in |
|---|---|---|
| `fast_search_p0.txt`, `fast_search_p1.txt` | Two consecutive full fast-search pages, same query | S1 |
| `fast_search_short.txt` | A last page with fewer than 20 items | S1 |
| `fast_search_empty.txt` | A genuinely empty result (keyword with no match over open water) | S1 |
| `fast_search_past_cap.txt` | Response for an offset beyond the cap | S1 |
| `preview_place.txt` | One preview-place response | S1 |
| `search_state_full.json` | `JSON.stringify` of the whole state on a search page | S2 |
| `search_state.txt` | Just the prefixed payload string from that state | S2 |
| `search_state_anemic.json` | Homepage state with no records | S2 |
| `scroll_xhr_p1.txt` | A scroll-time search response (only if S2 confirms branch N) | S2 |
| `place_state_full.json`, `place_state.txt` | Whole state and payload string for one fully populated place | S2 |
| `place_state_sab.txt` | A service-area business: no address, phone present | S2 |
| `place_state_no_website.txt` | A place with no website and no hours | S2 |
| `feed_cards.html` | Outer HTML of a result feed with at least 20 cards and the end marker | S2 |
| `consent_<lang>.html` | Consent interstitial as served for `en`, `de`, `fr` at minimum | S2 |
| `limited_view_search_state.txt` | A search state captured under the limited view (only if S3 reproduces it) | S3 |
| `synthetic_block_sorry.html`, `synthetic_block_recaptcha.html`, `synthetic_consent_<lang>.html` | Hand-written minimal pages carrying only our markers and labels | written by hand |
| `expected/<fixture>.json` | Hand-verified expected `Place` values for each parser fixture | written by hand |
| `MANIFEST.json` | Per fixture: capture date, Chrome version, `hl`, query, transport, sanitized flag, SHA-256 | generated |

**Capture.** Spike scripts under `spikes/` save response bodies and `JSON.stringify(window.APP_INITIALIZATION_STATE)` byte for byte, at a human pace (one search every few seconds, a handful of searches in total). Real block pages are stored only if met by chance; none is provoked.

**Sanitization** (`spikes/sanitize_fixture.py`, run before commit; positions and array lengths are preserved):

1. In every detected business array set slots `57`, `157`, `175`, `142` to `null` (owner, reviews, snippets).
2. Replace photo URLs under `37` and `171` with `https://example.invalid/photo.jpg`.
3. Redact session-like tokens: any string value of query keys such as `ei`, `psi`, `ved`, `sid`, and any cookie or account identifier.
4. Fail the commit if a known personal-data slot is non-null or a redaction pattern still matches.

Drift fixtures are **not** stored: tests build them in memory by moving a slot in a loaded fixture.

## 12. Test plan

Unit tests live in `backend/tests/unit/maps/`. They use fixtures, `FakeClock`, `FakeRng`, a fake limiter, a scripted `GoogleTransport`, and a scripted `MapsPage`. No test touches the network. Target coverage: 90% for the pure files, 85% overall.

| Test | Proves |
|---|---|
| `test_dig_is_null_safe` | Missing index, non-list step, and negative index return "missing", never raise |
| `test_primary_path_wins_no_fallback_hit` | Value at the primary path gives no `fallback_hits` entry |
| `test_fallback_path_counts_hit` | City moved from `183.1.3` to `166` still parses and `fallback_hits["address.city"] == 1` |
| `test_validator_rejection_falls_through` | A country name at `183.1.6` is rejected and `243` wins |
| `test_all_candidates_invalid_emits_canary` | Rating 7.3 gives `None` and `canary:rating:1` |
| `test_canary_ranges` (parametrized) | Boundaries of every validator in 1.3, including `bool` rejected as number and `(0.0, 0.0)` rejected |
| `test_zero_review_count_preserved` | `review_count == 0` is kept, not turned into `None` |
| `test_review_count_text_fallback` | "1.234" and "1,234" at `4.3.1` both give 1234 with a fallback hit |
| `test_cid_derived_from_data_id` | Decimal of the second hex half; not counted as fallback |
| `test_cid_mismatch_yields_none` | Path value and derived value disagree: `None` plus warning |
| `test_no_rule_reads_owner_slots` | No candidate path starts with `57`, `157`, `175`, `142` |
| `test_index_literals_only_in_path_table` | Source scan finds positional subscripts only in `paths.py` |
| `test_prefix_with_newline_stripped` | `)]}'\n[...]` parses |
| `test_prefix_without_newline_stripped` | `)]}'[...]` parses |
| `test_no_prefix_accepted` | Plain JSON array parses |
| `test_bom_and_whitespace_before_prefix` | Leading BOM and spaces are tolerated |
| `test_trailing_data_tolerated` | Bytes after the JSON value give `trailing_data`, not an error |
| `test_html_raises_format_changed` | `<html>` input raises `FormatChanged("not_json")` |
| `test_oversize_raises_format_changed` | Input over 8,000,000 chars raises before decoding |
| `test_deep_nesting_raises_format_changed` | 100,000 nested brackets raise `FormatChanged("bad_json")`, no crash |
| `test_whole_state_envelope_unwrapped` | `search_state_full.json` and `search_state.txt` give identical places |
| `test_fast_locator_and_raw_count` | `fast_search_p0.txt` gives 20 places, `raw_count` 20, source `FAST_SEARCH`; a sponsored entry is skipped and not counted |
| `test_fast_locator_drift_uses_walk` | Records in the legacy `root[0][1][1:][14]` container, then moved elsewhere: same places, `_locator` hit |
| `test_place_root6_and_fallback` | `root[6]` used; moved to `root[7]` still found with `_locator` hit |
| `test_nested_related_places_not_emitted` | A business array nested inside another is not returned |
| `test_secondary_record_detection` | Slot `10` emptied: record still found through slot `78`, `_record` hit |
| `test_record_without_name_or_id_dropped` | Dropped with the right warning; other records unaffected |
| `test_one_bad_record_does_not_abort` | A record that makes a rule raise is skipped, the rest parse |
| `test_all_records_unusable_raises` | 3 or more records all without names raise `FormatChanged` |
| `test_small_payload_without_records_is_empty` | Anemic state gives empty result and `no_records` |
| `test_large_payload_without_records_raises` | 150,000-char payload with no records raises `FormatChanged` |
| `test_field_dead_warning` | 5 records with no location give `field_dead:location` |
| `test_golden_fixtures` (parametrized) | Every parser fixture equals its `expected/*.json` on every field |
| `test_unwrap_google_redirect` | `/url?q=https%3A%2F%2Fexample.com%2F&sa=U` gives `https://example.com/` |
| `test_unwrap_rejects_google_and_ad_hosts` | Google, ad, and `/aclk` links give `None`; `notgoogle.com` passes (suffix, not substring) |
| `test_hours_normalized_full_week` | 7 days, slots in order, narrow spaces replaced |
| `test_hours_partial_and_closed` | One-day input kept as one day; "Closed" kept |
| `test_hours_rejects_prose` | Free text in the hours slot gives `None` and a canary |
| `test_pb_builder_fields` | Offset, page size, zoom, and centre land in the right placeholders; span formula matches a hand value |
| `test_fast_stops_on_short_page` | 20 then 7 items: 2 pages, natural end |
| `test_fast_stops_on_empty_page` | Second page has zero items: stops |
| `test_fast_stops_on_no_new_unique` | Second page repeats the first: stops, no duplicates returned |
| `test_fast_stops_at_page_cap` | 10 full pages: stops, `saturated` true |
| `test_fast_stops_at_max_results` | Budget 30: stops after page 2, `saturated` false, nothing trimmed |
| `test_fast_acquires_limiter_per_extra_page` | 3 pages cause exactly 2 limiter acquisitions |
| `test_fast_retries_transport_then_blocks` | Timeout ×3 gives block `TIMEOUT`, waits 2 s and 4 s via `FakeClock`, earlier places kept |
| `test_saturation_threshold_on_natural_end` | 145 unique with a short last page is saturated; 99 unique with a short last page is not |
| `test_saturation_suppressed_outside_cell` | 120 results, none in the bbox: not saturated, warning present |
| `test_saturation_never_on_block_or_budget` | Causes `BLOCK`, `MAX_RESULTS`, `CANCELLED` give false |
| `test_classify_http` (parametrized) | Each row of 8.1: reCAPTCHA marker, `/sorry/` redirect, text marker, 429, 403, consent redirect, 503, HTML-with-200, valid payload |
| `test_captcha_marker_beats_status` | A 429 whose body has a reCAPTCHA marker is `CAPTCHA` |
| `test_markers_ignored_inside_payload` | A prefixed payload containing "unusual traffic" as business text is not a block |
| `test_block_returned_not_raised` | Every block kind comes back in `CollectResult.block` with places kept |
| `test_empty_clean_vs_anomaly` | Small recognised empty is clean; mid-size unrecognised empty is `EMPTY_ANOMALY` |
| `test_empty_guard_control_passes` | 5 empties, control returns results: all empty cells accepted, streak reset |
| `test_empty_guard_control_fails` | 5 empties, control returns nothing: fifth cell is `EMPTY_ANOMALY` |
| `test_empty_guard_without_last_good` | No earlier good search: accepted with `empty_streak_unverified` |
| `test_search_url_format` | Keyword quoting, 7-decimal centre, `zoomz`, `hl=en`, optional `gl` |
| `test_language_forced_warning` | `language="de"` still sends `hl=en` and warns |
| `test_single_result_redirect` | URL turns into `/maps/place/`: one place from `parse_place` |
| `test_scroll_stops_on_end_marker` | End marker on iteration 4 stops with `END_MARKER` |
| `test_scroll_stops_on_unchanged_height` | 3 unchanged readings stop; 2 do not |
| `test_scroll_stops_on_time_cap` | `FakeClock` passes 60 s: `TIME_CAP`, `incomplete:scroll_cap` when under half the threshold |
| `test_scroll_stops_on_iteration_cap` | 40 iterations stop the loop |
| `test_feed_without_cards_is_anomaly` | Feed present, zero cards after 3 iterations: `EMPTY_ANOMALY` |
| `test_anemic_state_reloads_once` | Exactly one reload, keyed on the built URL |
| `test_branch_n_merges_captured_batches` | Three captured responses merge by dedup key with the state records |
| `test_branch_n_handler_never_raises` | A body read that fails adds a warning only |
| `test_branch_d_skips_known_and_reads_rest` | Links already covered by state records are not opened |
| `test_branch_d_budget_exhausted_warns` | Unread links are reported as `incomplete:place_pages:<n>` |
| `test_parse_place_href` | Extracts hex pair, coordinates, feature id, place id; malformed href gives `None` fields |
| `test_no_user_agent_override` | Context options never contain `user_agent`; launch uses `channel="chrome"` and `headless=False` |
| `test_resource_blocking` | image, media, font aborted; script, stylesheet, xhr continued |
| `test_page_closed_on_cancel` | Cancelling `collect` closes the page and re-raises `CancelledError` |
| `test_consent_form_action_first` | A `consent.google` form is used before any label |
| `test_consent_labels` (parametrized, 12 languages) | Each language's reject control is found; an accept-only page gives `WALL` |
| `test_consent_wall_cases` | No control, still on consent after 10 s, and second appearance each give `CONSENT_WALL` |
| `test_consent_http_redirect_is_wall` | An HTTP redirect to a consent host is `CONSENT_WALL` |
| `test_hybrid_returns_fast_when_clean` | Browser is never called |
| `test_hybrid_no_fallback_on_ip_level_block` | `CAPTCHA`, `UNUSUAL_TRAFFIC`, `HTTP_429` return without touching the browser |
| `test_hybrid_falls_back_and_merges` | `HTTP_403` from fast: browser runs, union by key, warning `fast:fallback:http_403` |
| `test_hybrid_fast_switch` | 3 failures skip fast for 600 s, then one probe |
| `test_hybrid_format_changed_in_fast` | Fast raises `FormatChanged`: browser result returned; both raising propagates |
| `test_detail_no_request_when_nothing_needed` | No transport call |
| `test_detail_fills_only_missing_needed` | Existing phone is not overwritten; only `needed` fields change |
| `test_detail_identity_mismatch_fills_nothing` | Different `data_id` gives empty `filled` |
| `test_detail_name_and_distance_corroboration` | No shared id type: same name within 150 m accepted, 400 m rejected |
| `test_detail_missing_optional_is_success` | A matched record with no phone does not count toward the kill switch |
| `test_detail_kill_switch_cycle` | 3 failures open; no request while open; one probe after 120 s; failure doubles the cooldown |
| `test_detail_block_not_double_counted` | A 429 returns `block` and leaves the kill-switch counter at 0 |
| `test_limited_view_detected` | 10 places with ratings and no counts give `limited_view` |
| `test_headless_ua_rejected` | A browser reporting `HeadlessChrome` raises `ConfigError` before any search |
| `test_limited_view_small_batch_no_verdict` | 9 places: no warning |
| `test_warnings_contain_no_scraped_text` | No warning or `detail` string contains a fixture's business name |

Integration tests (in `tests/integration/`, specified in [11-quality.md](11-quality.md)) drive real Chrome against the fake Google server for: consent then search, scroll to end marker, branch N capture, cancellation leaves no Chrome process.

## 13. Acceptance criteria

- [ ] Implements `PlaceParser`, `PlaceCollector` ×3, `DetailEnricher` exactly as in 01; `mypy --strict` and `ruff` clean; import-linter shows `maps` importing `domain` only.
- [ ] Every index position lives in `paths.py`; changing one position is a one-line change.
- [ ] Every parser fixture matches its expected file on every field (100%).
- [ ] Moving any single slot that has a fallback keeps the field and raises the matching `fallback_hits` count.
- [ ] `FormatChanged` is raised only for the conditions in 2.8; no other exception escapes for remote conditions.
- [ ] Every `BlockKind` used here has a test; blocks are returned with the places gathered so far.
- [ ] Each stop rule in 3.3 and 4.3 has its own test; saturation follows 3.4 in both collectors.
- [ ] No `user_agent` override, no stealth library, no challenge interaction anywhere in the package (source-scan test).
- [ ] No owner or review slot is read (test); no sentinel strings; unknown is `None`.
- [ ] No direct sleep, clock, or randomness (ruff banned-API rule).
- [ ] Cancelling a collect closes its page and context; no Chrome process survives `aclose()`.
- [ ] Each file is under about 300 lines; public functions have docstrings; the folder has a README.
- [ ] Measured once by hand against real Google (not in CI): fast mode returns more than 50 businesses in under 10 s for one city-centre cell.
- [ ] Every UNVERIFIED item is closed by an ADR from S1, S2, or S3, and this file is updated to match.

## 14. Pitfalls to design against

| Pitfall (source) | Guard |
|---|---|
| Blob indexes shift over time (G) | One path table, ordered fallbacks, validators, `fallback_hits`, canary warnings |
| Falsy-default bugs dropping `0`, `""`, `false` (H) | `is None` checks only; test for `review_count == 0` |
| First match grabs a neighbour's value (H) | Positional parsing plus identity check; reject when ambiguous |
| Review prose matching hours or address patterns (H) | Review slots never read; `hours_ok` rejects prose |
| Empty sea cells mistaken for saturation (H) | Saturation needs at least one in-cell result |
| Blocked emptiness mistaken for "no results" (kit) | Empty-shape check plus control search every 5 empties |
| No end-of-list check, scroll never ends when the marker changes (G, GMapsScraper) | Three independent stops: marker, unchanged height, time cap; plus iteration cap |
| Consent handler knows three languages (G) | Form-action match first, then a 12-language data table |
| In-page navigation leaves the homepage state (H) | Always direct `goto`; one anemic-state reload |
| Reload loop keyed on a mutable URL (H) | Counter per collect call, keyed on the URL we built |
| A URL query bypasses the language pin (GMapsScraper) | `hl` is appended by one URL builder to every request, including harvested links |
| Locale-dependent selectors (GMapsScraper) | Data from state blobs; selectors use `role` and `href` only |
| One bad result aborts the whole query (GMapsScraper) | Per-rule and per-record guards |
| "Not Available" placeholders (GMapsScraper) | `None` only |
| Timeout reported as success (G) | Caps produce warnings and never a silent natural end |
| Fast mode hardcodes the viewport (G) | Span computed from zoom and latitude |
| Fast mode cannot combine with grid (G) | Collector is stateless per `CellQuery`; grid lives in `coverage` |
| Headless limited view hides review counts (kit) | Batch detector, mode switch, warning; never a UA edit |
| Failures counted twice (H) | Blocks go to the breaker only; the kill switch counts strategy failures only |
| Optional fields tripping the breaker (H) | A matched record without the field is a success |
| Breaker that never recovers or trips on one failure (H) | Threshold 3, single probe after cooldown, doubling capped at 960 s |
| Read-modify-write races on counters (H) | One `asyncio.Lock` per switch or guard |
| Enrichment overwriting good data with null (H) | Detail merge fills `None` fields only |
| Quadratic regexes on oversized input (H) | Length caps before every regex; anchored patterns; walk budgets |
| Substring blacklist dropping legitimate domains (H) | Registrable-domain suffix match in `unwrap_url` |
| Driver closed but not quit, leaked processes (GMapsScraper) | `finally` on every page; `aclose()` tears down browser and Playwright |
| Scraped text leaking into logs or agent context (kit) | Warnings and `detail` are machine codes; logs carry ids and counts only |
| SOCKS5 with credentials cannot work in Chrome (kit) | Rejected by `reliability` at configuration time; `maps` only consumes `Proxy` |

## 15. Contract change requests and settings

**Resolved — see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md).** C1–C6 and C8 accepted, C7 rejected for Phase 1. The settings below are final and listed in 01 §7.2 (plus `fast_page_size` 20 and `fast_max_pages` 10 in 01 §7.1); `maps_saturation_min_results` and `maps_limited_view_auto_headed` were dropped.

| Setting | Default | Reason |
|---|---|---|
| `maps_fast_enabled` | `true` | Switch fast mode off if the endpoint dies |
| `maps_fast_transport` | `auto` | `httpx`, `in_page`, or `auto` (httpx first; S1 proved it works) |
| `maps_fast_user_agent` | `None` | `None` = the installed Chrome's own UA, read once at start (S1, D:S4) |
| `maps_fast_timeout_s` | 15 | Whole-request timeout for one fast page |
| `maps_fast_off_after_failures` | 3 | Consecutive fast transport failures before hybrid skips fast |
| `maps_fast_off_s` | 600 | How long hybrid skips fast before one probe |
| `maps_saturation_min_in_cell` | 1 | Stops splitting cells whose results all lie outside them |
| `maps_empty_streak_limit` | 5 | Empties between control searches |
| `maps_force_hl_en` | `true` | Deterministic markers and weekday names |
| `maps_browser_mode` | `headed_offscreen` | `headed_offscreen` or `headed` (S3) |
| `maps_limited_view_min_batch` | 10 | Smallest batch that can prove a limited view |
| `maps_scroll_data_source` | `network` | `network` (S2) or `links` |
| `maps_nav_timeout_s` | 30 | Navigation timeout |
| `maps_feed_wait_s` | 15 | Wait for feed or single-result redirect (G: 10 s + 5 s) |
| `maps_state_wait_s` | 15 | Wait for the state blob, before and after one reload |
| `maps_scroll_max_iterations` | 40 | About 8 productive scrolls reach the cap; the rest is slack |
| `maps_scroll_time_cap_s` | 60 | Matches the one-minute default seen in research note 02 |
| `maps_scroll_unchanged_limit` | 3 | Between G's 1 and GMapsScraper's 5 |
| `maps_scroll_settle_ms` | 2500 | Longest wait for the feed to grow after a scroll |
| `maps_place_page_concurrency` | 2 | Branch D and strategy Q page loads in parallel |
| `maps_collect_budget_s` | 300 | Hard ceiling for one browser `collect` call |
| `maps_context_max_uses` | 50 | Context retirement by use count |
| `maps_context_max_age_s` | 1800 | Context retirement by age |
| `maps_browser_max_pages` | 200 | Browser recycle (G recycles after 200) |
| `maps_detail_timeout_s` | 10 | H's detail timeout |
| `maps_detail_kill_threshold` | 3 | H's kill-switch threshold |
| `maps_detail_kill_cooldown_s` | 120 | H's probe delay |
| `maps_detail_allow_place_page` | `true` | Permit strategy Q as the detail fallback |
| `maps_max_payload_chars` | 8000000 | About 9 times the largest payload seen in the notes |
