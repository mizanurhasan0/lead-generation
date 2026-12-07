"""One length cap for every text-like cell, so no writer truncates and formats stay identical.

Review findings 5 and 6 of 07-export-cli: the joined text of a list is capped like every other
cell, and text is capped one character below Excel's limit, before the CSV guard's apostrophe.
"""

import io

import pytest
import structlog
from openpyxl import load_workbook

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export import (
    COLUMNS,
    TruncationCounter,
    build_row,
    clean_text,
    columns_for,
    encode_csv_text,
)
from leadatlas.export.values import EXCEL_CELL_LIMIT, TEXT_CAP, clean_list
from tests.unit.export.fixture_leads import fixture_leads
from tests.unit.export.helpers import (
    csv_records,
    decode_csv,
    decode_ndjson,
    decode_xlsx,
    export_bytes,
)

FULL = columns_for(ExportProfile.FULL)


def _with_categories(lead: LeadView, categories: tuple[str, ...]) -> LeadView:
    """``lead`` with the given ``categories`` (a LIST column of the FULL profile)."""
    fields = lead.model_dump() | {"place": lead.place.model_dump() | {"categories": categories}}
    return LeadView.model_validate(fields)


def test_cap_leaves_room_for_the_guard_apostrophe() -> None:
    """Finding 6: a guarded cell at the cap is at most the Excel limit after the apostrophe."""
    canonical = clean_text("=" + "x" * 40_000)
    assert canonical is not None
    assert len(canonical) == TEXT_CAP == EXCEL_CELL_LIMIT - 1
    assert canonical.endswith("\N{HORIZONTAL ELLIPSIS}")
    assert len(encode_csv_text(canonical, excel_text=True)) == EXCEL_CELL_LIMIT


def test_guard_caps_oversized_input_from_other_callers() -> None:
    """The guard keeps its promise even for text that did not come through ``build_row``."""
    raw = "=" + "y" * EXCEL_CELL_LIMIT
    out = encode_csv_text(raw, excel_text=True)
    assert len(out) == EXCEL_CELL_LIMIT
    assert out == "'" + raw[: TEXT_CAP - 1] + "\N{HORIZONTAL ELLIPSIS}"
    assert encode_csv_text("x" * TEXT_CAP, excel_text=True) == "x" * TEXT_CAP


def test_joined_list_text_is_capped_with_whole_items() -> None:
    """Finding 5: the joined list text, not only each item, stays within the cap."""
    assert clean_list(("a" * 20_000, "b" * 20_000, "c")) == ("a" * 20_000,)
    assert clean_list(("x" * (TEXT_CAP - 3), "y")) == ("x" * (TEXT_CAP - 3), "y")
    assert clean_list(("x" * (TEXT_CAP - 2), "y")) == ("x" * (TEXT_CAP - 2),)
    # A single item too long is cut like any text, with the ellipsis.
    single = clean_list(("z" * (TEXT_CAP + 5),))
    assert single == ("z" * (TEXT_CAP - 1) + "\N{HORIZONTAL ELLIPSIS}",)


def test_dropped_list_items_are_counted() -> None:
    """A list that loses items is a cut like any other: counted, so the exporter logs it."""
    counter = TruncationCounter()
    assert clean_list(("a" * 20_000, "b" * 20_000, "c"), counter) == ("a" * 20_000,)
    assert counter.cells == 1
    clean_list(("a", "b"), counter)
    clean_list(("x" * (TEXT_CAP - 3), "y"), counter)
    assert counter.cells == 1


@pytest.mark.parametrize("fmt", list(ExportFormat))
async def test_long_lists_are_identical_in_every_format(fmt: ExportFormat) -> None:
    """Finding 5: CSV, XLSX and NDJSON carry the same list, and no cell is too long for Excel."""
    lead = _with_categories(fixture_leads()[0], tuple(f"{i:05d}" + "z" * 9_000 for i in range(6)))
    expected = [build_row(lead, FULL)]
    by_key = dict(zip((c.key for c in COLUMNS), expected[0], strict=True))
    categories = by_key["categories"]
    assert isinstance(categories, tuple)
    assert len("; ".join(categories)) <= TEXT_CAP
    _, csv_b = await export_bytes([lead], ExportFormat.CSV)
    _, nd_b = await export_bytes([lead], ExportFormat.JSON)
    _, xl_b = await export_bytes([lead], ExportFormat.XLSX)
    assert (
        decode_csv(csv_b, FULL) == decode_ndjson(nd_b, FULL) == decode_xlsx(xl_b, FULL) == expected
    )
    assert max(len(f) for f in csv_records(csv_b)[1]) <= EXCEL_CELL_LIMIT
    ws = load_workbook(io.BytesIO(xl_b)).worksheets[0]
    assert all(len(str(c.value or "")) <= EXCEL_CELL_LIMIT for c in next(ws.iter_rows(min_row=2)))
    with structlog.testing.capture_logs() as logs:
        await export_bytes([lead], fmt, ExportProfile.FULL)
    cuts = [e for e in logs if e["event"] == "export.truncated_cells"]
    assert len(cuts) == 1
    assert cuts[0]["cells"] == 1
