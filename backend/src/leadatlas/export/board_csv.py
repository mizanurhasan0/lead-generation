"""CSV download of the lead board: every row, formula-guarded, with the open-data attribution."""

import codecs
import csv
import io
from collections.abc import AsyncIterator, Iterable, Sequence
from typing import IO, Final

from leadatlas.domain import LeadBoardRow, LeadSourceFilter
from leadatlas.export.guard import encode_csv_text

BOARD_CSV_COLUMNS: Final = (
    "name", "category", "phone", "phone_type", "email", "website_url", "social_url",
    "address", "rating", "review_count", "score", "confidence", "source",
)  # fmt: skip

OVERTURE_ATTRIBUTION: Final = (
    "Contains Overture Maps Foundation data. Licence depends on the original source "
    "(CDLA-Permissive-2.0 or Apache-2.0; not verified). "
    "https://docs.overturemaps.org/guides/places/"
)
OSM_ATTRIBUTION: Final = (
    "Contains OpenStreetMap data, (c) OpenStreetMap contributors, ODbL 1.0. "
    "https://www.openstreetmap.org/copyright"
)
"""A column of its own on every row that carries open data, so the file stays plain CSV."""


def _encoded(rows: Iterable[Sequence[object]]) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode("utf-8")


def _cells(row: LeadBoardRow) -> list[object]:
    data = row.model_dump(mode="json")
    credits = []
    if row.source is LeadSourceFilter.OVERTURE or row.also_in_overture:
        credits.append(OVERTURE_ATTRIBUTION)
    if row.source is LeadSourceFilter.OSM or row.also_in_osm:
        credits.append(OSM_ATTRIBUTION)
    values = [*(data[c] for c in BOARD_CSV_COLUMNS), " | ".join(credits) or None]
    # Scraped text is untrusted: the project's formula guard applies to every text cell.
    return [encode_csv_text(v, excel_text=True) if isinstance(v, str) else v for v in values]


async def write_board_csv(batches: AsyncIterator[Sequence[LeadBoardRow]], out: IO[bytes]) -> int:
    """Write a UTF-8 (with BOM) CSV of all ``batches`` to ``out``; returns the row count."""
    out.write(codecs.BOM_UTF8 + _encoded([(*BOARD_CSV_COLUMNS, "attribution")]))
    count = 0
    async for batch in batches:
        out.write(_encoded([_cells(row) for row in batch]))
        count += len(batch)
    return count
