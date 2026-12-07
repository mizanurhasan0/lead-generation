# 07. Export and CLI

Scope: `backend/src/leadatlas/export/` (Part A) and `backend/src/leadatlas/cli/` (Part B). Phase 1, except webhook delivery (A.7), which is Phase 2.
Depends on: [01-contracts.md](01-contracts.md) (normative), [05-storage.md](05-storage.md), [06-jobs-reliability.md](06-jobs-reliability.md), [04-enrich.md](04-enrich.md) (`SafeFetcher`).

Layer rules ([00-overview.md](00-overview.md)): `export` imports `domain` only and reaches other modules through ports. `cli` calls `jobs` and repositories through the composition root and holds no business logic.

## 0. How this file fits the sibling specs

| # | Fact taken from a sibling spec | Used in |
|---|---|---|
| S1 | 05 section 8: `LeadFilter` has `job_id`, `in_area`, `sort`; `BusinessRepo.stream(flt)` is ordered by the filter's sort with `business_id` as the last tie-break | 6, Part B |
| S2 | 05 section 7 and table `export_file`: `ExportRepo` has `create`, `get`, `set_running`, `set_ready`, `set_failed`, `list(page)`; the row stores `row_count`, `size_bytes`, `path` (relative to the export directory), `expires_at`. Expired rows and their files are removed by `MaintenanceRepo.sweep` | 6 |
| S3 | 06: `JobService` has `estimate`, `create`, `cancel`, `resume`; reads use `JobRepo.get` / `JobRepo.list`. `build_container(settings, role="cli")` builds the full pipeline, and "the CLI may run a job in-process by calling `JobRunner.run` directly with the same container" | Part B |
| S4 | 06 section A7: the export task is named `run_export`, payload `{"export_id": "<uuid>"}`, dedup key `run_export:<export_id>`, max 3 attempts, slot class `aux`; its handler is owned by this module and registered in `TaskRegistry` by `bootstrap.py`. Delivery is at-least-once, so the handler is idempotent | 6.2 |
| S5 | 06 B6: the health service reports a `worker` component from the worker heartbeat row (alive when younger than 120 s) | 15 |

# Part A — `export`

## 1. Design in one paragraph

One ordered registry of `ColumnDef` objects is the only description of what an exported lead looks like. A single function turns a `LeadView` into a row of typed, already sanitised values. Three small writers (CSV, XLSX, NDJSON) only *encode* that row. The webhook `leads.batch` event and the CLI summary counters consume the same rows. No writer ever reads a `LeadView` field directly, so formats cannot diverge.

## 2. Column definitions (`export/columns.py`)

```python
class ColType(StrEnum):
    TEXT, URL, PHONE, ID, INT, FLOAT, BOOL, DATETIME, LIST, JSON

CellValue = str | int | float | bool | datetime | tuple[str, ...] | JsonValue | None

@dataclass(frozen=True, slots=True)
class ColumnDef:
    key: str                                   # snake_case, unique, the JSON field name
    header: str                                # human header for CSV and XLSX, unique
    getter: Callable[[LeadView], CellValue]    # pure, total (never raises for a valid LeadView)
    type: ColType
    profiles: frozenset[ExportProfile]         # FULL contains every column
    decimals: int | None = None                # FLOAT only
    since: int = 1                             # export schema version that introduced it

COLUMNS: tuple[ColumnDef, ...]                 # the registry, order is the export order
EXPORT_SCHEMA_VERSION: int = 1
def columns_for(profile: ExportProfile) -> tuple[ColumnDef, ...]   # registry order, filtered
```

Type meaning (the *canonical value* is what tests compare across formats):

| Type | Getter returns | Canonical value |
|---|---|---|
| `TEXT`, `URL` | `str | None` | cleaned string (2.3) |
| `PHONE`, `ID` | `str | None` | cleaned string; flagged so XLSX uses the text number format |
| `INT` | `int | None` | int |
| `FLOAT` | `float | None` | `round(x, decimals)` |
| `BOOL` | `bool | None` | bool |
| `DATETIME` | aware `datetime | None` | UTC, seconds precision, text `YYYY-MM-DDTHH:MM:SSZ`; a naive value is an error |
| `LIST` | `tuple[str, ...]` | tuple of cleaned, non-empty strings; empty tuple becomes `None` |
| `JSON` | JSON-compatible value or `None` | the value with every string leaf and key cleaned; empty dict/list becomes `None` |

Enum values are exported as their lower-case string value. `None` stays `None` in every format (rule 5 of the overview: no sentinel strings).

### 2.1 Append-only rule

1. New columns are appended at the end of `COLUMNS` with `since = EXPORT_SCHEMA_VERSION + 1`.
2. A released column is never removed, renamed (key or header), retyped, reordered, or moved between profiles.
3. `tests/unit/export/golden/columns_v1.json` (list of `[key, header, type, profiles]`) must be a prefix of the current registry. Adding a column means adding a new golden file, not editing an old one.

### 2.2 Contact selection (`leadatlas.domain.selection`, pure; 07-CR2 accepted)

```python
def ranked_contacts(site: WebsiteProfile | None, kind: ContactKind,
                    platform: SocialPlatform | None = None) -> tuple[Contact, ...]
def best_contact(site, kind, platform=None) -> Contact | None      # first of ranked_contacts
```

- `site is None` or `site.mismatch` gives an empty result.
- Order: `is_official` true first, then `confidence` descending, then `value` ascending (deterministic tie-break).
- "Best email" below means `best_contact(lead.website, EMAIL)`. Social column `facebook` means `best_contact(lead.website, SOCIAL, FACEBOOK)`, and so on.
- `email_verified`: `True` if the best email has `MX_OK`, `False` if it has `MX_FAIL`, otherwise `None` (a check that did not run is not "invalid").

### 2.3 Text cleaning (`export/values.py`, applied once, before any writer)

`clean_text(s: str) -> str | None`, applied to every string leaf (cells, list items, JSON keys and values):

1. Replace each of `\r\n`, `\r`, `\n`, `\t`, U+000B, U+000C, U+0085, U+2028, U+2029 with one space.
2. Delete every remaining character in U+0000–U+001F, U+007F–U+009F, U+FFFE, U+FFFF, and unpaired surrogates. (NUL and control characters break XLSX XML and some CSV readers.)
3. Collapse runs of spaces to one; strip leading and trailing spaces.
4. If longer than 32,766 characters, cut to 32,765 and append `…`. The cap is one below Excel's cell limit of 32,767, so the CSV guard's apostrophe (3.2) still fits.
5. Empty result is `None`.

Because cleaning happens in `build_row`, the three formats always carry the same characters. Embedded newlines therefore never appear in any output.

List items: after cleaning, any `;` inside an item is replaced with `,` (the list separator is `"; "`). Items are kept whole: once the joined text would exceed 32,766 characters, that item and all later ones are dropped, and the cell counts once in `truncated_cells`. JSON text: `json.dumps(value, ensure_ascii=False, separators=(",", ":"))`, key order as produced by the getter. If the JSON text of one cell exceeds 32,766 characters the cell value becomes `{"truncated": true}` in all formats and the exporter increments a `truncated_cells` counter that is logged.

### 2.4 Column list

Profile column: **C** = `COMPACT` and `FULL`; **F** = `FULL` only. `COMPACT` is exactly columns 1–21. `p` = `lead.place`, `w` = `lead.website`, `t` = `w.tech`. Any path through a `None` object yields `None`. A row that lists several keys defines that many consecutive columns, in the order written.

| # | key | header | type | P | Value |
|---|---|---|---|---|---|
| 1 | `name` | Name | TEXT | C | `p.name` |
| 2 | `primary_category` | Category | TEXT | C | `p.primary_category` |
| 3 | `phone` | Phone | PHONE | C | `lead.phone.e164` (listing phone only) |
| 4 | `phone_type` | Phone Type | TEXT | C | `lead.phone.line_type` |
| 5 | `email` | Email | TEXT | C | best email `.value` |
| 6 | `email_verified` | Email Verified | BOOL | C | see 2.2 |
| 7 | `email_flags` | Email Flags | LIST | C | best email flags, in `ContactFlag` declaration order |
| 8 | `website_url` | Website | URL | C | `p.website_url` |
| 9 | `website_kind` | Website Kind | TEXT | C | `lead.website_kind` |
| 10 | `address` | Address | TEXT | C | `p.address.full` |
| 11 | `city` | City | TEXT | C | `p.address.city` |
| 12 | `country_code` | Country | TEXT | C | `p.address.country_code` |
| 13 | `rating` | Rating | FLOAT(1) | C | `p.rating` |
| 14 | `review_count` | Reviews | INT | C | `p.review_count` |
| 15 | `score` | Score | INT | C | `lead.score.total` |
| 16–19 | `facebook`, `instagram`, `linkedin`, `whatsapp` | Facebook, Instagram, LinkedIn, WhatsApp | URL | C | best contact of that platform |
| 20 | `maps_url` | Google Maps URL | URL | C | `p.maps_url` |
| 21 | `place_id` | Place ID | ID | C | `p.ids.place_id` |
| 22 | `business_id` | LeadAtlas ID | ID | F | `str(lead.business_id)` |
| 23–24 | `cid`, `data_id` | CID, Data ID | ID | F | `p.ids.cid`, `p.ids.data_id` |
| 25 | `categories` | All Categories | LIST | F | `p.categories` |
| 26 | `street` | Street | TEXT | F | `p.address.street` |
| 27 | `postal_code` | Postal Code | ID | F | `p.address.postal_code` |
| 28 | `region` | Region | TEXT | F | `p.address.region` |
| 29–30 | `latitude`, `longitude` | Latitude, Longitude | FLOAT(7) | F | `p.location.lat`, `p.location.lng` |
| 31 | `plus_code` | Plus Code | TEXT | F | `p.plus_code` |
| 32 | `timezone` | Timezone | TEXT | F | `p.timezone` |
| 33 | `phone_national` | Phone (National) | PHONE | F | `lead.phone.national` |
| 34 | `phone_region` | Phone Region | TEXT | F | `lead.phone.country_code` |
| 35 | `phone_valid` | Phone Valid | BOOL | F | `lead.phone.is_valid` |
| 36 | `phone_raw` | Phone (As Listed) | PHONE | F | `p.phone_raw` |
| 37 | `emails_all` | All Emails | LIST | F | ranked EMAIL values, max 10 |
| 38 | `email_confidence` | Email Confidence | FLOAT(2) | F | best email `.confidence` |
| 39 | `email_official` | Email Official | BOOL | F | best email `.is_official` |
| 40 | `email_host` | Email Host | TEXT | F | `w.email_host` |
| 41 | `website_phones` | Website Phones | LIST | F | ranked PHONE values, max 10 |
| 42–48 | `youtube`, `tiktok`, `x`, `pinterest`, `telegram`, `threads`, `github` | YouTube, TikTok, X, Pinterest, Telegram, Threads, GitHub | URL | F | best contact of that platform |
| 49 | `website_domain` | Website Domain | TEXT | F | `w.domain` |
| 50 | `website_final_url` | Website Final URL | URL | F | `w.final_url` |
| 51 | `website_fetch_status` | Website Fetch Status | TEXT | F | `w.fetch_status` |
| 52 | `website_pages_crawled` | Pages Crawled | INT | F | `w.pages_crawled` |
| 53 | `website_title` | Website Title | TEXT | F | `w.title` |
| 54 | `website_description` | Website Description | TEXT | F | `w.description` |
| 55 | `website_mismatch` | Website Mismatch | BOOL | F | `w.mismatch` |
| 56 | `website_error` | Website Error | TEXT | F | `w.error` |
| 57 | `website_crawled_at` | Website Crawled At | DATETIME | F | `w.crawled_at` |
| 58 | `cms` | CMS | TEXT | F | `t.cms` |
| 59 | `pixels` | Ad Pixels | LIST | F | `t.pixels`, in `Pixel` declaration order |
| 60–61 | `mobile_friendly`, `https` | Mobile Friendly, HTTPS | BOOL | F | `t.mobile_friendly`, `t.https` |
| 62 | `price_level` | Price Level | TEXT | F | `p.price_level` |
| 63 | `status_text` | Status | TEXT | F | `p.status_text` |
| 64 | `description` | Description | TEXT | F | `p.description` |
| 65 | `hours` | Opening Hours | JSON | F | `{weekday: [slot, ...]}` in `Weekday` order |
| 66 | `attributes` | Attributes | JSON | F | `{group: [option, ...]}`, groups sorted by name |
| 67–70 | `reservation_url`, `order_url`, `menu_url`, `thumbnail_url` | Reservation URL, Order URL, Menu URL, Thumbnail URL | URL | F | the `p.` field of the same name |
| 71 | `score_profile` | Score Profile | TEXT | F | `lead.score.profile` |
| 72 | `score_parts` | Score Breakdown | JSON | F | `[{"name","points","reason"}, ...]` in stored order |
| 73 | `distance_m` | Distance (m) | INT | F | `round(lead.distance_m)` |
| 74 | `in_area` | In Area | BOOL | F | `lead.in_area` |
| 75 | `source` | Source | TEXT | F | `p.source` |
| 76–78 | `fetched_at`, `first_seen_at`, `last_seen_at` | Fetched At, First Seen, Last Seen | DATETIME | F | `p.fetched_at`, `lead.first_seen_at`, `lead.last_seen_at` |
| 79 | `contacts` | All Contacts | JSON | F | see below |

`contacts` (79): the first 25 contacts of the site ordered by kind (`EMAIL`, `PHONE`, `SOCIAL`) then by the 2.2 ranking, each as `{"kind","value","platform","confidence","official","flags":[...],"sources":[...]}` with at most 2 sources, each source cut to 200 characters. `confidence` rounded to 2 decimals.

Not exported: nothing from `Place` is withheld; review text, reviewer data, and owner profiles are never collected (overview rule 3), so no column exists for them.

## 3. CSV rules (`export/writers/csv.py`, `export/guard.py`)

### 3.1 Byte format

| Item | Rule |
|---|---|
| Encoding | UTF-8, BOM `EF BB BF` written once at the start of the file |
| Delimiter, quote | `,` and `"`; an embedded `"` is doubled (RFC 4180) |
| Record terminator | `\r\n`, including after the last record |
| Header | First record: the `header` of each column, encoded as text cells |
| `None` | Empty field, no quotes |
| `INT`, `FLOAT` | Bare numeral, never quoted. `FLOAT` text is `f"{x:.{decimals}f}"` with trailing zeros and a trailing `.` removed; `-0` becomes `0`. Never exponent notation |
| `BOOL` | `true` / `false`, as a text cell |
| Every other type | Text cell: **always** enclosed in double quotes, after the guard in 3.2 |
| `LIST` | Items joined with `"; "`, then treated as one text cell |
| `JSON` | Compact JSON text (2.3), then treated as one text cell |

Text cells are always quoted so that no value can inject a delimiter or a record break, whatever the reader. Implement the field encoder by hand (`'"' + s.replace('"', '""') + '"'`); do not depend on `csv` module quoting modes. Embedded newlines cannot occur (2.3).

### 3.2 Formula-injection guard and Excel text preservation

Applied to every text cell value `s` (already cleaned), in this order:

```python
DIGITY_RE = re.compile(r"[+]?[0-9][0-9 ()./;+\-]{0,253}", re.ASCII)
TRIGGERS  = frozenset("=+-@\t\r\n" "＝＋－＠")     # incl. full-width = + - @
DDE_RE    = re.compile(r"[\s=+\-@]*[A-Za-z][A-Za-z0-9_.]{0,31}\|[^|\r\n]{0,200}!\S", re.ASCII)

def encode_csv_text(s: str, *, excel_text: bool) -> str:      # returns the unquoted field content
    if DIGITY_RE.fullmatch(s):                 # 1. numeric-looking text
        return f'="{s}"' if excel_text else s
    first = s.lstrip("  ")[:1]
    if first in TRIGGERS or DDE_RE.match(s):   # 2. could be read as a formula or a DDE call
        return "'" + s
    return s                                   # 3. plain text
```

1. **Numeric-looking text** (digits plus phone punctuation only, at most 254 characters): E.164 phones (`+8801712345678`), national numbers with a leading zero, CIDs, postal codes, a business literally named `24/7`. In Excel mode it is written as the text formula `="+8801712345678"` (on disk, after CSV quoting: `"=""+8801712345678"""`). The pattern admits no letters, quotes, `=`, `@`, `|` or `!`, so the wrapped content is a constant string and cannot carry a payload. The 254 limit keeps the literal under Excel's 255-character limit for strings inside formulas.
2. **Guarded text**: the first non-space character is one of `=`, `+`, `-`, `@`, TAB, CR, LF (or a full-width form of the first four), or the value starts with a DDE shape (`app|topic!item`, optionally after trigger characters). A single apostrophe is prefixed. Bounded quantifiers keep the DDE check linear.
3. Everything else is written unchanged.

Why this does not corrupt data:

- **Phone numbers** never reach step 2: they match step 1 and keep `+` and leading zeros.
- **Negative numbers** (for example `longitude` `-90.4125`) are `INT`/`FLOAT` cells. They are produced by our own number formatter, never pass through the guard, and are written bare. Only text can be attacker-controlled.
- **JSON cells** start with `{` or `[` and are never triggered.

**Decision: text formula, not apostrophe, for numeric-looking text.** An apostrophe is a "treat as text" marker only when typed into Excel or stored in XLSX. Read from a CSV it is shown as a literal character, so every phone would display as `'+880…` and stay wrong after copy, save, or CRM upload. The text formula displays a clean value in Excel and Google Sheets (and in LibreOffice when "Evaluate formulas" is ticked on import), keeps `+` and leading zeros, and stops Excel from turning long digit strings into `8.80E+12` or `1/2` into a date. The cost is that non-spreadsheet readers see `="…"`. That cost is handled three ways: XLSX and NDJSON carry the plain value; `decode_csv_text` (below) reverses the wrapper; and the setting `export_csv_excel_text=false` writes numeric-looking text bare for CRM and dialer imports (safe for the same reason as in point 1; the guard in step 2 is unchanged).

`decode_csv_text(field: str) -> str` (used by tests and any re-import): strip a full `="…"` wrapper; else strip one leading apostrophe if the remainder would have been guarded. Known ambiguity, accepted: an original value that itself starts with an apostrophe followed by a trigger character.

## 4. XLSX rules (`export/writers/xlsx.py`)

| Item | Rule |
|---|---|
| Library, mode | `openpyxl`, `Workbook(write_only=True)`; rows are streamed to temp storage, memory stays flat |
| Sheets | First sheet `Leads`. A sheet holds the header plus at most 1,048,575 data rows; the next row opens `Leads 2`, `Leads 3`, … with the header repeated. The row count returned is the total across sheets |
| Header | Row 1, bold font only. `freeze_panes = "A2"` and column widths are set **before** the first row is appended (write-only requirement) |
| Column widths | By type: `INT`/`FLOAT`/`BOOL` 10, `PHONE`/`ID`/`DATETIME` 22, `TEXT`/`LIST` 28, `URL` 40, `JSON` 50 |
| `INT`, `FLOAT`, `BOOL` | Native numeric / boolean cells |
| All text types | String cells with the data type **forced to string** after the value is assigned, so a value starting with `=` is stored as text and never as a formula. No apostrophe and no `="…"` wrapper: the stored value equals the canonical value |
| `PHONE`, `ID` | Additionally number format `@` (text), so editing the cell later does not convert it |
| `DATETIME` | The canonical ISO text (openpyxl rejects timezone-aware datetimes; text also keeps formats identical) |
| `LIST`, `JSON` | Same text as CSV before the guard |
| Hyperlinks | Never set `cell.hyperlink`, never emit `HYPERLINK()`. URLs are plain text |
| Not used | Autofilter, formulas, comments, images, defined names, data validation |

Finalisation: `wb.save(dest)` runs in `end()`. It is CPU-bound; the exporter runs writer calls in a thread (section 6).

## 5. JSON rules (`export/writers/ndjson.py`)

**Decision: `ExportFormat.JSON` is NDJSON** (one JSON object per line), not an array. A reader can process it line by line in constant memory, a truncated file is still parseable up to the last full line, and the line count equals the row count.

| Item | Rule |
|---|---|
| Encoding | UTF-8, no BOM, `ensure_ascii=False`, separators `(",", ":")` |
| Line | One object per lead, terminated by `\n`; an empty export is an empty file |
| Field names | The column `key` (snake_case), in registry order |
| Nulls | Every key of the profile is always present; unknown is `null` |
| Types | `INT`/`FLOAT` numbers (float rounded to `decimals`), `BOOL` booleans, `LIST` arrays of strings, `JSON` nested values (not double-encoded), all else strings |
| Guard | None. JSON has no formula semantics; values are the canonical values |
| File extension, media type | `.ndjson`, `application/x-ndjson` |

## 6. Streaming exporter and export task

### 6.1 `LeadExporter` (`export/exporter.py`, implements the `Exporter` port)

```python
class LeadExporter:
    def __init__(self, *, columns=COLUMNS, batch_rows: int, csv_excel_text: bool) -> None
    async def export(self, leads: AsyncIterator[LeadView], *, fmt, profile, dest: BinaryIO) -> int

class RowWriter(Protocol):        # sync; one implementation per format
    def begin(self) -> None
    def write_rows(self, rows: Sequence[Row]) -> None
    def end(self) -> None
```

Algorithm:

1. `cols = columns_for(profile)`; create the writer for `fmt`; `await to_thread(writer.begin)`.
2. `async for lead in leads`: `row = build_row(lead, cols)`; append to a buffer; when the buffer holds `batch_rows` rows, `await to_thread(writer.write_rows, buffer)` and clear it.
3. Flush the rest, `await to_thread(writer.end)`, return the number of rows.

Rules: memory is O(`batch_rows`), independent of the stream length. There is **no row cap**; the exporter writes every lead the iterator yields or fails. A getter that raises is a bug: the exception propagates and the export fails (no skipped rows, no silent truncation). An empty stream is a valid export: CSV has BOM plus header, XLSX has one header-only sheet, NDJSON is empty.

### 6.2 Export task (`export/service.py`, handler for `run_export`, payload `{"export_id": str}`)

Files live in `settings.export_dir`. Stored name: `<export_id>.<sha256>.<ext>` (`csv`, `xlsx`, `ndjson`), where `<sha256>` is the checksum of the file's own bytes. The name is built from the id, checksum and format only, never from user input, and is what `export_file.path` holds (relative, never absolute). Readers use the stored `path`; because a name determines its content, the recorded checksum and size always match the file there, however concurrent deliveries interleave.

1. Load the record. Missing, `ready`, `failed` or `expired` → stop (for example a redelivered task after success). Otherwise `ExportRepo.set_running(id)`. Leftovers of earlier attempts are not touched here (6.3 removes them).
2. Create a temporary file of this attempt's own, `<export_id>.<ext>.<token>.part` (`mkstemp`: mode 0600, `O_CREAT | O_EXCL | O_NOFOLLOW`), so concurrent attempts never share one.
3. `rows = await exporter.export(BusinessRepo.stream(record.filter), fmt=…, profile=…, dest=file)`.
4. Flush, give the open file (`fchmod`) the permissions of a normally created file, `fsync`, close. Compute size and SHA-256 by a **second sequential read** of the file in 1 MiB chunks (do not hash on the write path: the ZIP writer may seek).
5. Atomic rename to the stored name (a file already there holds the same bytes). `set_ready(id, row_count=rows, size_bytes=…, sha256=…, path=…, expires_at = now + export_ttl_s)` (`sha256`: CR1). When the write is refused because another delivery recorded a different file first, this delivery removes its own file.
6. On any exception: delete the `.part` file and re-raise so the queue retries (06: 3 attempts with backoff). On the last attempt, or for an error that cannot succeed on retry (a getter bug, disk full), call `set_failed(id, error)` first (if that is refused because the export is already final or failed, end quietly); `error` is a short class-level text (`"storage: …"`, `"disk: no space"`), never row content.

Download (`GET /exports/{id}/download`, [08-api.md](08-api.md)) streams the finished file in chunks. Download file name: `leadatlas-<slug>-<YYYYMMDD-HHMM>-<profile>.<ext>`, where `slug` is the job name (or `leads`) reduced to `[a-z0-9-]`, max 40 characters.

### 6.3 Cleanup (`export.service.cleanup_files(now)`, called from the worker's maintenance loop, 06 A7.5)

1. `MaintenanceRepo.sweep(now)` (05 section 12) deletes `export_file` rows past `expires_at` and returns their paths; delete those files. A download of a swept export is `404`/`410` (08).
2. A `running` row created more than 6 hours ago with no live `run_export:<id>` task is set `failed("stale")`.
3. Scan `export_dir`. Only names the export task could have produced are ever deleted. A `.part` file is deleted when it has not been written for 1 hour, or at once when step 2 failed its export. A finished file is deleted only when it is at least 1 hour old (grace period: it may be being published right now, after the rows were read) and either step 2 failed its export, or no `ready` row references it and its export is not `pending` or `running`.

### 6.4 CLI exports

The CLI (`leadatlas search --out`, `leadatlas export`) uses the same `LeadExporter` and writes to the user's path through `write_export_to_path(path, leads, fmt, profile, overwrite=…) -> ExportResult(rows, size_bytes, sha256, published)`: a hidden, uniquely named temporary file `.<name>.<token>.part` in the same directory (a user's own `<path>.part` is never touched), then publish. With `--overwrite` that is an atomic rename. Without it, it is a no-clobber hard link (an exclusive create followed by a rename where hard links are unsupported), so a file that appeared during the export is kept and the export fails. It creates no `export_file` record.

## 7. Webhook delivery (Phase 2, `export/webhook/`)

### 7.1 Events and payload

| Event | When | `data` |
|---|---|---|
| `job.started` | Job enters `RUNNING` the first time | `job_id`, `name`, `keywords_count`, `collect_mode`, `enrich_mode` |
| `job.finished` | Job reaches `COMPLETED`, `PARTIAL`, `FAILED` or `CANCELLED` | `job_id`, `name`, `status`, `stop_reason`, `places_found`, `places_new`, `duration_s` |
| `export.ready` | Export reaches `READY` | `export_id`, `format`, `profile`, `rows`, `size_bytes`, `sha256`, `download_path` |
| `leads.batch` | After `job.finished` with status `COMPLETED` or `PARTIAL`, for hooks subscribed to it | `job_id`, `batch_index`, `final: bool`, `profile`, `schema_version`, `leads: [ {key: value, …}, … ]` |
| `health.alert` | Canary failure or `FORMAT_CHANGED` | `kind`, `target`, `detail` |
| `webhook.test` | Test button / registration | `message: "ping"` |

`leads.batch` rows are produced by `build_row` with the hook's `lead_profile` and have exactly the NDJSON object shape (section 5), `webhook_batch_rows` leads per delivery, in-area leads only, ordered by `business_id`. The task `push_webhook_leads` (`{"webhook_id", "job_id"}`, dedup key `push_webhook_leads:<webhook_id>:<job_id>`) streams the leads and creates one delivery per batch; memory stays O(batch).

Body (UTF-8 JSON, one object):

```json
{"id": "<delivery uuid>", "event": "job.finished", "created_at": "2026-11-27T10:15:00Z",
 "api_version": 1, "data": { ... }}
```

Headers on every request: `Content-Type: application/json`; `User-Agent: LeadAtlas-Webhook/<version>`; `X-LeadAtlas-Event` (event name); `X-LeadAtlas-Delivery` (delivery uuid, identical on every retry so receivers can deduplicate); `X-LeadAtlas-Timestamp` (Unix seconds at send time); `X-LeadAtlas-Signature: v1=<hex>` where hex = HMAC-SHA256(secret, `timestamp + "." + raw_body_bytes`).

The signature is mandatory. The secret is 32 random bytes (base64url), generated at registration, returned once, stored encrypted. Receivers should reject timestamps older than 5 minutes. Comparison helpers use `hmac.compare_digest`.

### 7.2 URL validation and SSRF

`validate_webhook_url(url) -> str | None` (reason on failure), syntactic part:

- scheme is exactly `https`; no userinfo; no fragment; length ≤ 2,000;
- host is a DNS name with at least one dot, not an IP literal, not `localhost`, no `xn--` label, no trailing-dot tricks (normalise, then compare);
- port is absent, 443, or in 1024–65535.

Network part, through the `SafeFetcher` port (see change request CR3): the host must resolve **only** to public addresses under the same rules as website fetching (no loopback, private, link-local, CGNAT, multicast, documentation ranges; IPv6 equivalents; embedded IPv4 re-checked), and the connection is pinned to the validated address.

| When | Check |
|---|---|
| Registration and update | syntactic + `SafeFetcher.check_target(url)`; failure is a validation error, nothing is stored |
| Every send attempt | syntactic again + `SafeFetcher.post(...)`, which re-resolves, validates and pins. A hook that was valid yesterday is not trusted today |
| Redirects | Never followed. Any 3xx is a permanent failure for that delivery |

Limits: `webhook_max_hooks` hooks in total (default 10); request timeout `webhook_timeout_s` (default 10 s, total); at most 1 KiB of the response body is read and it is discarded. Only the HTTP status and a short error class are stored.

### 7.3 Delivery and retry (task `deliver_webhook`, payload `{"delivery_id": str}`, dedup key `deliver_webhook:<delivery_id>`)

1. Load the delivery and its hook. Hook disabled or deleted: mark `ABANDONED`, stop.
2. Build headers, sign, `SafeFetcher.post`.
3. `2xx`: mark `DELIVERED`, reset the hook's `consecutive_failures`.
4. Retryable (connection error, timeout, `408`, `429`, `5xx`): if attempts remain, re-enqueue with the next wait from `webhook_retry_waits_s` (default 30, 120, 600, 3600 s, each ±20% via `Rng`); otherwise mark `FAILED`.
5. Not retryable (other `4xx`, any `3xx`, `UNSAFE_TARGET`, invalid URL): mark `FAILED` at once.
6. On `FAILED`: increment `consecutive_failures`; at `webhook_disable_after_failures` (default 20) set `enabled = false`, `disabled_reason = "too many failures"` and write an audit entry.

Retries are queue tasks with a delay (CR6), never in-process sleeps, so they survive restarts. The queue's own retry is not used for the schedule (max attempts 1); the handler re-enqueues explicitly. The exact body bytes are stored with the delivery until it is terminal, then cleared (the row is kept 30 days for the delivery log). For a `leads.batch` series, a `FAILED` batch abandons the remaining batches of that push.

## 8. File layout

```
export/
├── columns.py   values.py   guard.py                  # sections 2 and 3 (pure); selection lives in domain
├── writers/     base.py csv.py xlsx.py ndjson.py      # RowWriter implementations
├── exporter.py  service.py                            # LeadExporter; run_export handler, cleanup_files, write_export_to_path
└── webhook/     events.py validate.py sign.py deliver.py push.py     # Phase 2
tests/unit/export/golden/     columns_v1.json, compact.csv, full.csv, *.ndjson, xlsx cell dumps
```

`export/__init__.py` re-exports `LeadExporter`, `COLUMNS`, `columns_for`, `EXPORT_SCHEMA_VERSION`.

## 9. Test plan (export)

| # | Test | Method | Pass condition |
|---|---|---|---|
| E1 | Golden CSV, both profiles | Fixed list of 6 fixture leads → bytes | Byte-identical to `golden/compact.csv`, `golden/full.csv` (BOM, CRLF, quoting) |
| E2 | Golden NDJSON, both profiles | Same leads | Byte-identical to golden files |
| E3 | Golden XLSX | Same leads; reopen with `load_workbook` | Cell values, data types, number formats, freeze pane, sheet name equal the golden cell dump (JSON); no `<f>` element in sheet XML |
| E4 | Column registry is append-only | Compare with `golden/columns_v1.json` | Golden is a prefix; keys and headers unique; `COMPACT` ⊂ `FULL` |
| E5 | Identical values across formats | Property test (Hypothesis) over generated `LeadView`s: export three formats, decode each back to canonical values | All three equal `build_row` output for every cell |
| E6 | Injection cases (CSV) | Names such as `=HYPERLINK("http://x","y")`, `+SUM(1)`, `-2+3`, `@SUM(A1)`, `\t=1`, ` =1`, `＝1`, `cmd|' /C calc'!A0`, `=cmd|' /C calc'!A0` | Each field starts with `'` after unquoting; none starts with a trigger |
| E7 | Injection cases (XLSX) | Same values | Cell data type is string; value equals input; no formula cells |
| E8 | Phone and id preservation | `+8801712345678`, `01712345678`, CID of 20 digits, postal code `01234` | CSV field is `="…"`; with `excel_text=False` it is the bare value; XLSX cell is text with format `@`; `decode_csv_text` round-trips |
| E9 | Negative and small numbers | `longitude=-90.4125`, `0.00001`, `-0.0` | CSV `-90.4125`, `0.00001`, `0`; never quoted, never exponent |
| E10 | Control characters and newlines | NUL, `\x0b`, `\r\n`, U+2028 inside name and JSON values | Removed or replaced per 2.3 in all formats; XLSX save does not raise |
| E11 | Unknown values | Lead with no phone, website, score | Empty CSV fields, empty XLSX cells, `null` in NDJSON; no `"None"`, `"N/A"` |
| E12 | Constant memory on a large stream | 200,000 generated leads into each format, `tracemalloc` | Peak traced memory < 64 MiB and does not grow between 50k and 200k rows |
| E13 | No silent cap | Stream of N leads (N = 1,500 and 12,345) | Returned rows == N == rows in file |
| E14 | XLSX sheet split | Writer with the sheet limit patched to 1,000; 2,500 rows | Sheets `Leads`, `Leads 2`, `Leads 3`; header on each; total 2,500 |
| E15 | Getter failure | Column whose getter raises | `export` raises; task marks `FAILED`; no final file, no `.part` left |
| E16 | Export task happy path | Fake repos, temp dir | Status `READY`; `rows`, `size_bytes`, `sha256` match the file; atomic rename used |
| E17 | Redelivered task | Run the `run_export` handler twice; run it after a simulated crash that left a `.part` file | Second run is a no-op; the retry produces one correct file |
| E18 | Cleanup | Swept, orphan, stale-running fixtures with a fake clock | Files deleted; stale row `failed("stale")`; referenced files untouched |
| E19 | Webhook URL validation | Table of URLs (http, IP literal, `localhost`, userinfo, punycode, port 22, private-resolving host via fake `SafeFetcher`) | Each rejected with the expected reason |
| E20 | Webhook signature | Known secret, timestamp, body | Header equals a precomputed HMAC; retry keeps the delivery id |
| E21 | Webhook retry policy | Fake `SafeFetcher` returning 500, 500, 200 / 400 / 302 / timeout ×5 | Waits follow the schedule; terminal states as in 7.3; hook disabled after the limit |
| E22 | `leads.batch` equals NDJSON | Same leads through push and NDJSON writer | Objects identical |

## 10. Acceptance criteria (export)

1. `Exporter` port implemented; mypy strict and import-linter pass; `export` imports no other project module than `domain`.
2. Tests E1–E18 pass in Phase 1; E19–E22 in Phase 2. Branch coverage of `guard.py`, `values.py` and `domain/selection.py` is 100%.
3. A CSV produced from the Phase 1 demo job opens in Excel with phones showing `+` and leading zeros, no formula executes, and non-ASCII names (Bangla, German) render correctly.
4. No code path outside `columns.py` names a `LeadView` field for output purposes.

## 11. Pitfalls from research (export)

| Pitfall seen in reference projects | Our rule |
|---|---|
| Two export paths diverged (13 vs 57 columns); status said "success" beside an empty email | One registry, one `build_row`; derived values come from the same selection function |
| Bulk export silently clamped to 1,000 rows | No cap; row count is recorded and tested (E13) |
| CSV headers taken from the first row; later rows with extra keys broke the file; nested lists written as language repr | Static column list; nested values are JSON text |
| Empty result returned a different content type | Empty export is a valid file of the requested format |
| Sentinel strings ("N/A", "Not Available") | `None` everywhere |
| JSON/XLSX rewritten per row | Streaming writers, flat memory |
| Apostrophe guard applied to phones, or no guard at all | Typed columns; numeric-looking text handled before the guard |
| Webhook validated only as a string; no DNS pinning; redirects followed | Resolve, validate and pin on every send through `SafeFetcher`; no redirects |
| Quadratic regexes on oversized input | All guard patterns are anchored and bounded; cells are length-capped first |

# Part B — `cli`

## 12. Overview

Typer application, entry point `leadatlas = "leadatlas.cli.main:app"`. It is the Phase 1 user interface and stays supported afterwards (operations, debugging, AI-agent use).

Global options (before the command): `--json` (one JSON object on stdout instead of human text), `-v/--verbose` (repeatable: INFO, DEBUG logs on stderr), `-q/--quiet` (no progress), `--no-color`, `--version`.

Output channels: progress, prompts and logs go to **stderr**; results (tables, summaries, `--json` objects) go to **stdout**.

### 12.1 Exit codes

| Code | Meaning |
|---|---|
| 0 | Success; job `COMPLETED` |
| 1 | Failure: job `FAILED`, a failed check (`doctor`, `canary`, `db migrate --check`), export write error, unexpected error |
| 2 | Job `PARTIAL` (file still written); `canary` inconclusive (blocked or offline) |
| 64 | Usage error: bad option, conflicting options, missing confirmation in a non-interactive shell |
| 65 | Input data error: location not found, unknown job id, ambiguous id prefix |
| 69 | Service unavailable: database unreachable, migrations not at head, open data unavailable |
| 78 | Configuration error (`ConfigError`) |
| 130 | Cancelled: Ctrl-C, or the user answered "no" at the confirmation |

Click's default usage-error code is 2, which would collide with "partial". All mapping therefore lives in one place: the app's group class overrides `main()` to run with `standalone_mode=False` and convert `click.UsageError` → 64, `click.Abort`/`KeyboardInterrupt` → 130, `ConfigError` → 78, `LocationNotFound`/`NotFound` → 65, `StorageError`/`QueueError` → 69, `typer.Exit(n)` → n, anything else → 1 (message on stderr, traceback only with `-v`).

## 13. Commands

Shared option groups:

**Search options** (used by `search` and `estimate`):

| Option | Type / default | Notes |
|---|---|---|
| `KEYWORDS...` | 1..20 arguments | Each 2..120 characters. Optional when `--keywords-file` is given |
| `--keywords-file PATH` | — | One keyword per line; blank lines and lines starting with `#` ignored; merged with arguments, duplicates removed, order kept |
| `--city TEXT` | — | `CityLocation`. Exactly one of `--city`, `--center`, `--bbox` is required |
| `--country CC` | — | ISO alpha-2; `JobSpec.country_code` (CR5 accepted). With `--city` it must equal the city's country |
| `--center LAT,LNG` | — | Requires `--radius` |
| `--radius VALUE` | — | Number with optional unit: `5`, `5km`, `800m`. No unit means km. Converted to metres, 100..200,000 |
| `--bbox MIN_LAT,MIN_LNG,MAX_LAT,MAX_LNG` | — | `BBoxLocation` |
| `--language CODE` | `en` | |
| `--mode fast|detailed|hybrid` | `hybrid` | `CollectMode` |
| `--enrich off|homepage|key_pages|deep` | `key_pages` | `EnrichMode` |
| `--verify-emails / --no-verify-emails` | on | |
| `--tech / --no-tech` | on | |
| `--max-results INT` | none | |
| `--max-duration DURATION` | `1h` | `90s`, `45m`, `2h`, or plain seconds |
| `--grid-cell-km FLOAT` | auto | `GridOptions.initial_cell_km` |
| `--grid-max-depth INT` | 4 | |
| `--grid-saturation INT` | 100 | |
| `--grid-max-cells INT` | 400 | |
| `--strict-clip / --no-strict-clip` | on | |
| `--score-profile NAME` | `default` | |
| `--name TEXT` | `"<first keyword> — <location text as typed>"`, cut to 120 | Job name |

**Output options** (used by `search`, `jobs resume`, `export`):

| Option | Default | Notes |
|---|---|---|
| `--out PATH` | `./leadatlas-<slug>-<first 8 hex of job id>.<ext>` | Parent directory must exist and be writable |
| `--format csv|xlsx|json` | From the `--out` extension (`.csv`, `.xlsx`, `.ndjson`/`.json`/`.jsonl`); else `csv` | A conflict between `--format` and the extension is a usage error |
| `--profile compact|full` | `compact` | |
| `--include-out-of-area` | off | Default export filter is `in_area = true` |
| `--overwrite` | off | Without it an existing `--out` file is a usage error, checked **before** the job starts |
| `--no-export` | off | Skip the file (not on `export`) |

### 13.1 Command table

| Command | Purpose | Specific options | Exit |
|---|---|---|---|
| `leadatlas search` | Estimate, confirm, run a job in-process, export, summarise | search options, output options, `-y/--yes` | 0 / 2 / 1 / 130 by job status |
| `leadatlas estimate` | Print the `PlanEstimate` only; nothing is persisted | search options | 0 |
| `leadatlas jobs list` | Recent jobs: short id, status, stage, places, created, name | `--limit INT` (20, max 200) | 0 |
| `leadatlas jobs show JOB` | One job: spec summary, status, stop reason, progress, timestamps | `--show-error` prints `Job.error` | 0 |
| `leadatlas jobs cancel JOB` | Request cooperative cancel | — | 0; 1 on `Conflict` |
| `leadatlas jobs resume JOB` | Resume a `PARTIAL`, `FAILED`, `CANCELLED` or interrupted `RUNNING` job in-process (section 15), then export and summarise like `search` | output options | as `search`; 1 on `Conflict` |
| `leadatlas export` | Export stored leads without running a job | `--job JOB` or `--all` (one required); `--has-email`, `--has-phone`, `--min-score INT`, `--min-rating FLOAT`, `--min-reviews INT`, `--website-kind KIND` (repeatable); output options | 0 |
| `leadatlas enrich-site URL` | Debug one website crawl; nothing is stored | `--mode` (`key_pages`), `--name TEXT`, `--phone E164`, `--category TEXT`, `--country CC` (listing hints; `--name` defaults to the domain label), `--show-values` | 0; 1 if `fetch_status` is not `HTTP`/`RENDERED` |
| `leadatlas doctor` | Environment checks | `--offline` skips network checks | 0 / 1 |
| `leadatlas canary` | Run the known-answer search and report field coverage | `--keyword TEXT`, `--city TEXT` override the configured canary | 0 pass / 1 drift / 2 inconclusive |
| `leadatlas db migrate` | Apply Alembic migrations to head | `--check` (only verify, exit 1 if not at head), `--sql` (print SQL, apply nothing) | 0 / 1 |
| `leadatlas user create` | Create a user; the way to bootstrap the first admin | `--email TEXT` (required), `--role admin|member` (`member`), `--password-stdin` | Phase 1: always 64. Phase 2: 0; 1 if the email exists |
| `leadatlas user set-password` | Reset a password (no email reset flow exists) | `--email TEXT`, `--password-stdin` | Phase 1: always 64. Phase 2: 0; 65 if unknown |

`leadatlas overture import` loads Overture Maps places as a second lead source: exactly one of
`--city` (with optional `--country`) or `--bbox`; `--file PATH` reuses a download; `--data-dir`
(default `data/overture`). It prints the area, the places stored, the data file and any unusable
lines skipped. Exit 0; 64 for a bad location or an area over 1 square degree; 69 when the open
data is unavailable (`OpenDataUnavailable`: download failed, timed out or over the size cap, or
the file is empty or mostly unusable) or the database is. Stored places are listed by the stopgap
page `webview/serve.py`, whose CSV download holds every match.

In Phase 1 both `user` commands are declared (so `--help` is complete) but only report that they are not available until Phase 2 (they need the `User` model and `UserRepo` of 08) and exit 64.

`JOB` is a full job UUID or a unique prefix of at least 8 hex characters. Passwords are read from a hidden prompt (twice) or from stdin; never from an option value or an environment variable. Password rules are those of [08-api.md](08-api.md) section 2.

`doctor` checks (each prints `ok`, `warn` or `fail` plus a one-line hint):

| Check | How | Fail when |
|---|---|---|
| Python | `sys.version_info` | < 3.13 |
| Settings | Load `Settings` | `ConfigError`; `secret_key` missing or shorter than 32 characters |
| Database | Connect, `SELECT 1`, server version | Unreachable; PostgreSQL < 16 |
| Migrations | Alembic current vs head | Not at head (hint: `leadatlas db migrate`) |
| Chrome | Playwright launch with `channel="chrome"`, headless, open `about:blank`, close | Chrome missing or launch error |
| Export directory | Create and delete a temp file in `export_dir` | Not writable |
| DNS (skipped with `--offline`) | Resolve `www.google.com` and `nominatim.openstreetmap.org`; MX lookup for `gmail.com` through the verifier's resolver | Any lookup fails (`warn` if only MX fails) |

`enrich-site` prints fetch status, pages crawled, mismatch flag, elapsed time, and contact **counts** per kind and platform. Extracted values are printed only with `--show-values`, a human debugging aid that agents must not use.

### 13.2 Examples

```bash
leadatlas search "dentist" --city "Dhaka" --country BD --out dentists.xlsx
leadatlas search "cafe" "coffee shop" --center 23.7806,90.4074 --radius 3km --mode fast --enrich off -y
leadatlas search --keywords-file kw.txt --bbox 40.70,-74.02,40.80,-73.93 --max-duration 30m \
    --grid-max-depth 3 --profile full --format json --out nyc.ndjson --yes
leadatlas estimate "plumber" --city "Austin" --country US
leadatlas jobs show 3f2a9c1e
leadatlas jobs resume 3f2a9c1e --out plumbers.csv --overwrite
leadatlas export --job 3f2a9c1e --has-email --min-score 60 --profile compact --out hot.csv
leadatlas enrich-site https://example.com --mode deep --name "Example Dental" --country US
leadatlas doctor
leadatlas user create --email owner@example.com --role admin
leadatlas --json search "gym" --city "Sylhet" --country BD -y    # one JSON summary on stdout
```

## 14. Console UX

### 14.1 Estimate and confirmation (`search`)

```
Plan: 2 keywords × 36 cells = 72 searches (cells may split up to depth 4)
Estimated time: 12–25 min   Mode: hybrid   Enrichment: key_pages
Warning: large area; consider --max-duration above 1h
Start? [y/N]
```

- `PlanEstimate.warnings` are printed verbatim (they are generated by our planner, not scraped).
- `--yes` skips the prompt. Without `--yes` and with a non-interactive stdin the command exits 64 with "refusing to prompt; pass --yes". Answering no exits 130; nothing was created.

### 14.2 Live progress

On a TTY one line is redrawn every `cli_progress_interval_s`:

```
[collecting] cells 37/120 (2 blocked) · places 412 (388 new) · details 0/0 · sites 0/0 · 03:12
```

Fields come from `Job.progress`: `stage`, `cells_done/cells_total`, `cells_blocked`, `places_found`, `places_new`, `details_done/details_total`, `websites_done/websites_total`, elapsed since `started_at`. Not a TTY (pipe, CI, agent): one plain line on each stage change and at most every 15 s, `progress stage=collecting cells=37/120 blocked=2 places=412 new=388 details=0/0 sites=0/0 elapsed_s=192`. `--quiet` prints none. `--json` implies no redraw.

### 14.3 Final summary

```
Job 3f2a9c1e  PARTIAL (max_duration)  01:00:02
Cells      118/120 done, 2 blocked
Places     1,204 found, 1,150 new, 1,096 in area
Phones     1,010 (92%)      Emails    431 (39%)      Verified emails 402 (37%)
Socials    655 (60%)        Websites  812 crawled
Output     /abs/path/dentists.xlsx  (xlsx, compact, 1,096 rows, 412 KiB)
Resume with: leadatlas jobs resume 3f2a9c1e
```

- The stop reason is shown whenever the status is `PARTIAL` or `CANCELLED`, and the resume hint with it.
- For `FAILED` the summary prints "Job failed; see `leadatlas jobs show <id> --show-error`", not the error text.
- Rates are computed in the **same pass** as the export: a `StatsTap` async-iterator wrapper counts rows as they flow to the exporter, so the numbers always match the file. With `--no-export` the stream is consumed for counting only.

Counters: `leads` = every row streamed (the denominator); `phones` = column `phone` not `None`; `emails` = column `email` not `None`; `verified_emails` = column `email_verified` is `True`; `socials` = any social contact exists or `website_kind == SOCIAL_ONLY`; `websites` = `lead.website` present with `fetch_status` `HTTP` or `RENDERED`. Percentages are integers, rounded half up; `n/a` when `leads == 0`.

`--json` prints one object: `{"job_id","status","stop_reason","duration_s","cells":{"total","done","blocked"},"places":{"found","new","in_area"},"rates":{"leads","phones","emails","verified_emails","socials","websites"},"output":{"path","format","profile","rows","size_bytes","sha256"} | null}`.

### 14.4 Output hygiene (prompt-injection defence)

The CLI is designed to be driven by an AI agent later, so **text that came from the web never reaches stdout or stderr** in normal operation:

1. Summaries, progress lines and tables contain only counts, enum values, ids, timestamps, file paths, and text the user typed (keywords, job name, location as typed).
2. Not printed: business names, addresses, emails, phones, URLs, page titles, geocoder display names, remote error bodies, `Job.error` (unless `--show-error`).
3. Exceptions: `enrich-site --show-values` and `-vv` debug logs, both explicit opt-ins documented as "for humans".
4. Enforced by test C9.

### 14.5 Ctrl-C

First SIGINT during a run: print "Cancelling… (Ctrl-C again to quit now)", call `JobService.cancel(job_id)` (06 closes the browser contexts), keep polling until the job is terminal, then export what was collected (unless `--no-export`), print the summary, exit 130. Second SIGINT: exit 130 immediately; the job row stays `RUNNING` and is picked up by `leadatlas jobs resume` or by startup recovery.

## 15. In-process execution through the `jobs` API

Phase 1 needs no separate worker process, but the CLI must not have its own pipeline. It uses exactly the calls the API will use, plus an embedded worker:

1. Build `JobSpec` from options (Pydantic errors → exit 64, listing field and message). Run the output pre-flight (path, format, overwrite).
2. `async with open_runtime(settings) as rt` (section 16; `build_container(settings, role="cli")`). Failure to connect → 69; schema not current → 69 with the hint `leadatlas db migrate`.
3. `estimate = await rt.job_service.estimate(spec)`; print; confirm.
4. `job = await rt.job_service.create(spec, created_by=None)`. This persists the job and enqueues `run_job`, exactly as `POST /jobs` does.
5. Decide who runs it. If `settings.cli_embedded_worker` is true **and** no worker is alive (S5: heartbeat missing or older than 120 s): `run = asyncio.create_task(rt.runner.run(job.id))`, the same `JobRunner.run` the worker's `run_job` handler calls. Otherwise print "a worker is running; observing" and start nothing. This check prevents two orchestrators on one job.
6. Loop: `await rt.clock.sleep(cli_progress_interval_s)`; `job = await rt.jobs.get(job.id)` (`JobRepo`); render progress; stop when `job.status` is terminal and the runner task (if any) is done. While only observing, a job whose status and progress have not changed for 120 s gets one warning on stderr (job id, seconds, whether a worker heartbeat is current; also with `--quiet`), once per quiet stretch; the CLI keeps waiting.
7. The `run_job` task enqueued in step 4 stays in the queue. When a worker later claims it, the handler sees a terminal job and does nothing (06 idempotency rule). If the CLI process died mid-run, that same task is what resumes the job.
8. If the runner task raised: log, print the summary, exit 1; the job stays resumable.
9. Export (6.4) from `rt.businesses.stream(LeadFilter(job_id=job.id, in_area=True))` through `StatsTap`.
10. Print the summary; exit by status: `COMPLETED` 0, `PARTIAL` 2, `FAILED` 1, `CANCELLED` 130. An export error after a finished job exits 1.

`jobs resume` is the same from step 4, using `rt.job_service.resume(job_id)` (allowed from `PARTIAL`, `CANCELLED`, `FAILED`; a job left `RUNNING` by a dead process is recovered by running `rt.runner.run(job_id)` directly, after the same worker-alive check). `max_duration_s` is a budget per run (06 D7).

## 16. Runtime wiring and file layout

```python
@dataclass(frozen=True)
class CliRuntime:                # a view over the 06 Container built with role="cli"
    settings: Settings
    clock: Clock
    job_service: JobService     # estimate, create, cancel, resume
    runner: JobRunner           # run(job_id): the orchestrator, same code path as the worker
    jobs: JobRepo               # get, list
    businesses: BusinessRepo
    exporter: Exporter
    crawler: SiteCrawler        # enrich-site
    users: UserRepo             # user create / set-password
    health: HealthService       # worker-alive check, doctor
    canary: CanaryRunner        # 06 B5
    schema: SchemaTools         # 05: run_migrations, check_schema_current

runtime_factory: Callable[[Settings], AbstractAsyncContextManager[CliRuntime]]   # default wraps bootstrap
```

Commands are sync Typer functions that call `run_async(coro)`; they obtain the runtime only through `runtime_factory`, which tests replace with a fake.

```
cli/
├── main.py  options.py  runtime.py     # app + exit-code mapping; option parsers; CliRuntime, run_async, signals
├── render.py  stats.py                 # estimate, progress, summary, tables, JSON (no scraped text); StatsTap
└── commands/                           # search estimate jobs export enrich_site doctor canary db user
```

## 17. Test plan (CLI)

All tests use `typer.testing.CliRunner` and a fake `CliRuntime` built from `tests/fakes/` (fake clock, in-memory repos, scripted `JobService` and `JobRunner`). No network, no database.

| # | Test | Pass condition |
|---|---|---|
| C1 | Option parsing table: radius (`5`, `5km`, `800m`, `0`, `300km`), duration, bbox, center, keywords file | Correct `JobSpec`; invalid values exit 64 with the field named |
| C2 | Location exclusivity | Zero or two of `--city/--center/--bbox` → 64; `--center` without `--radius` → 64; `--country` with `--center` sets `JobSpec.country_code` |
| C3 | Exit codes by job status | Scripted jobs ending `COMPLETED`, `PARTIAL`, `FAILED`, `CANCELLED` → 0, 2, 1, 130 |
| C4 | Usage errors do not return 2 | Unknown option → 64 |
| C5 | Confirmation | Without `--yes` on non-TTY → 64; input `n` → 130 and `create` not called; `-y` → runs |
| C6 | Same API path | `search` calls `estimate`, `create`, `runner.run`, `jobs.get` in that order; with `cli_embedded_worker=false`, or with a live worker heartbeat, `runner.run` is not called and the CLI only observes |
| C7 | Partial run still writes the file | `PARTIAL(BLOCKED)`: file exists, summary shows the stop reason and resume hint, exit 2 |
| C8 | Summary counters equal the file | Rows in file == `leads`; phone/email counts equal non-empty cells in the columns |
| C9 | No scraped text in output | Fake leads whose name, address, email, title contain a sentinel token; token absent from stdout and stderr for `search`, `jobs show`, `export`, `enrich-site` (without `--show-values`) |
| C10 | Overwrite guard | Existing `--out` without `--overwrite` → 64 before `create` is called |
| C11 | Format inference | `.xlsx`, `.ndjson`, none, conflict with `--format` |
| C12 | `--json` | stdout is exactly one JSON object matching the schema; progress absent from stdout |
| C13 | Ctrl-C | Simulated SIGINT → `cancel` called once, file written, exit 130 |
| C14 | `jobs` subcommands | Prefix resolution (unique, ambiguous → 65, unknown → 65); `Conflict` → 1 |
| C15 | `doctor` | Each failing fake check gives exit 1 and a hint; `--offline` skips DNS |
| C16 | `user create` (Phase 2; in Phase 1 both `user` commands exit 64) | Password from stdin; weak password rejected; duplicate email → 1; password never echoed |
| C17 | `db migrate --check` | Not at head → 1; at head → 0 |

## 18. Acceptance criteria (CLI)

1. Phase 1 exit criterion from the plan: one `leadatlas search … --city …` command yields a file with more than 120 clean, deduplicated leads, with a correct summary.
2. C1–C17 pass; mypy strict; `cli` contains no pipeline logic (import-linter: `cli` may import `domain`, `bootstrap`, the `jobs` facade and the public API of `export`; nothing from `maps`, `coverage`, `enrich`, `scoring`, `reliability`, `storage`).
3. `leadatlas --help` and every command's `--help` list all options in this file with defaults.
4. Killing the process mid-run and running `leadatlas jobs resume <id>` finishes the job without duplicate leads.

## 19. Settings

Phase 1 settings are final in 01 §7.7; the `webhook_*` settings are deferred to Phase 2 with section 7.

| Setting | Default | Reason |
|---|---|---|
| `export_dir` | `./data/exports` | Where export files are written; one volume in Compose |
| `export_ttl_s` | 604,800 (7 days) | Files are regenerable; bounded disk use |
| `export_batch_rows` | 500 | Writer batch size; bounds memory |
| `export_csv_excel_text` | `true` | `false` writes numeric-looking text bare for CRM/dialer imports (3.2) |
| `webhook_max_hooks` (Phase 2) | 10 | Bound fan-out |
| `webhook_timeout_s` | 10 | Total request timeout |
| `webhook_retry_waits_s` | 30, 120, 600, 3600 | Five attempts in about 75 minutes |
| `webhook_batch_rows` | 100 | Rows per `leads.batch` delivery |
| `webhook_disable_after_failures` | 20 | Stop hammering a dead endpoint |
| `cli_embedded_worker` | `true` | Phase 1 runs jobs in-process; the CLI also stands back automatically when a worker heartbeat is alive |
| `cli_progress_interval_s` | 1.0 | Poll and redraw period |

## 20. Contract change requests

**Resolved — see [_reviews/decisions-phase1.md](_reviews/decisions-phase1.md).** CR1 accepted (`ExportFile`, `ExportStatus`, `ExportId`, `ExportRepo` in 01). CR2 accepted as pure functions in `leadatlas.domain.selection`. CR5 accepted (`JobSpec.country_code`). CR6 accepted (`TaskQueue.enqueue(..., delay_s)`; registering the webhook tasks stays Phase 2). CR7 accepted (06 A9 and A7.5). CR3 and CR4 deferred to Phase 2 with webhooks. The table is kept for reference.

Requests against [01-contracts.md](01-contracts.md) / `domain/`. Nothing here has been edited there.

| # | Request | Why | Until accepted |
|---|---|---|---|
| CR1 | To 05's `ExportRepo` / `export_file` (05 CR-5 leaves the DTO to this file): model `ExportFile(id: ExportId, status: ExportStatus, fmt: ExportFormat, profile: ExportProfile, filter: LeadFilter, row_count: int \| None, size_bytes: int \| None, sha256: str \| None, path: str \| None, error: str \| None, created_by: UserId \| None, created_at, finished_at: datetime \| None, expires_at: datetime \| None)` with `ExportStatus(StrEnum): PENDING, RUNNING, READY, FAILED, EXPIRED`; add column `sha256 text NULL`; `set_ready(id, *, row_count, size_bytes, sha256, path, expires_at)`; add `count_active(user_id) -> int` (pending or running) and `list_stale_running(before) -> Sequence[ExportFile]` | Checksum for download integrity; the per-user limit in 08; stale cleanup | Checksum omitted; limit and stale cleanup not enforced |
| CR2 | Move `ranked_contacts` / `best_contact` (2.2) into `domain.models` as pure functions | Export, API consumers and scoring must agree on "best email" | `export/select.py` owns them with a shared test-vector file |
| CR3 | Extend `SafeFetcher` with `async def post(self, url: str, *, body: bytes, headers: Mapping[str, str], timeout_s: float, max_bytes: int) -> FetchResult` (never follows redirects; same resolve-validate-pin path as `fetch`) and `async def check_target(self, url: str) -> str | None` (`None` = resolves only to public addresses, else a short reason) | Webhook SSRF defence must reuse the one implementation of public-IP validation and pinning | Webhook delivery (Phase 2) is blocked |
| CR4 | Add `WebhookId`; models `Webhook(id, url, events: frozenset[str], lead_profile: ExportProfile, enabled, consecutive_failures, disabled_reason, created_by, created_at)` (secret stored encrypted, never in the model) and `WebhookDelivery(id, webhook_id, event, status: PENDING|DELIVERED|FAILED|ABANDONED, attempt, last_http_status, last_error, created_at, finished_at)`; port `WebhookRepo` (CRUD, `get_secret(id)`, delivery create/get/update, `clear_body`) | Section 7 | Phase 2 only |
| CR5 | Add `country_code: str | None = None` to `JobSpec` (a hint for radius and bbox locations, used for phone default region and `CellQuery.country_code`) | `--country` is meaningless without `--city` today | The CLI rejects `--country` unless `--city` is given |
| CR6 | Add `TaskQueue.enqueue(..., delay_s: float \| None = None)` (the 06 queue already has `run_at` internally) and register tasks `deliver_webhook`, `push_webhook_leads` in 06's task table | Webhook retries need delayed tasks | Phase 2 only |
| CR7 | 06: expose `JobRunner` and the worker-alive check to `role="cli"` containers, and call `export.service.cleanup_files` from the maintenance loop | Section 15 and 6.3 | The CLI always runs in-process when `cli_embedded_worker` is true; cleanup runs at CLI and worker start only |
