# leadatlas.domain

Purpose: the shared vocabulary of every module: models, enums, ids, ports, errors and settings.
Spec: `docs/spec/01-contracts.md` (normative). Imports no other `leadatlas` package
(import-linter contract); only the standard library, Pydantic and pydantic-settings. It does no
I/O of its own; the one exception is `Settings`, which reads the environment and `.env`.

## Public API

Most names are imported from `leadatlas.domain`; settings from `leadatlas.domain.settings`, the
base types from `leadatlas.domain.base`.

| Where | What it holds |
|---|---|
| `models/` | Frozen value objects and read models: geography, `Place`, contacts and website profiles, `Job`, `LeadView` and scores, queries and pages, `ExportFile`, health records |
| `ports/` | `typing.Protocol` interfaces other modules code against: clock, queue, limiter, breaker (`infra.py`); maps and coverage (`collection.py`); crawl, scoring, export (`processing.py`); repositories (`storage.py`, `storage_ops.py`) |
| `enums/` | `StrEnum`s whose values are the member names in lower case |
| `settings/` | `Settings`, one group per module, from `LEADATLAS_*` variables |
| `errors.py` | `LeadAtlasError` and its subclasses |
| `ids.py` | `NewType` ids (`BusinessId`, `JobId`, `ExportId`, ...) |
| `selection.py` | `ranked_contacts`, `best_contact`: the one definition of "best contact" |
| `category_search.py` | `understand_category`: which kinds of business typed words mean (English and Bangla) |
| `search_intent.py` | `understand_search`: one typed line (English, Bangla, Banglish, typos) as kind, areas, contact wishes and order |
| `dhaka_areas.py` | `AREAS`, `area_by_key`: Dhaka areas, their spellings, and centres measured from the data |
| `typed_text.py` | `normal`, `words`, `closest`: one spelling for typed text, and typo correction |
| `base.py` | `DomainModel` and constrained types (`UtcDatetime`, `CountryCode`, `JsonValue`, ...) |

## Rules

- Models derive from `DomainModel`: immutable, unknown fields rejected.
- `UtcDatetime` rejects naive datetimes and converts aware ones to UTC.
- Unknown is `None`, never a sentinel string.
- A change to a model, port or setting is a contract change: update `01-contracts.md` with it.

## Tests

`make test` (`backend/tests/unit/domain/`). In-memory implementations of the ports are in
`backend/tests/fakes/`.
