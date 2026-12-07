# leadatlas.opendata

Purpose: open datasets as a second lead source. Today: Overture Maps places
(data recorded as CDLA Permissive 2.0 / Apache 2.0 depending on the source; not verified). Imports `leadatlas.domain` only.

| Name | Notes |
|---|---|
| `OvertureDownloader` | runs the pinned official client (`overturemaps`, MIT) through `uvx` with a minimal environment, in its own process group; areas above 1 square degree, a 15 minute run or a 2 GiB file are refused |
| `OvertureParser` | one GeoJSON-sequence line to `OpenPlace`; untrusted input, unknown is `None` |
| `read_batches` | streams a file with a line limit, counting unusable lines (refuses when most are); drops repeated ids, and same name + phone within 150 m that adds no contact |
| `file_slug` | file name for an area, cut when too long |

Use: `leadatlas overture import --city Dhaka --country BD`. Importing an area again replaces it in
one transaction; an empty or failed import keeps the old rows. Places live in `open_place`, apart
from `business`; `storage.PgLeadBoard` merges the two for reading (rule in
`docs/spec/05-storage.md` section 2.13). `webview/serve.py` shows the result; it is a stopgap
until the Phase 2 dashboard.

Limits: no ratings or reviews; contact details are not verified; the dataset documents
duplicates and low completeness. `confidence` is Overture's own value and may be unknown.

Test: `uv run pytest tests/unit/opendata tests/integration/db/test_lead_board*.py`.
