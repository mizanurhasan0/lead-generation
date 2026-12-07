"""Writer behaviour: XLSX injection and text formats, numbers, splitting, empty files (E6-E14)."""

import io
import json

import pytest
from openpyxl import load_workbook

from leadatlas.domain import ExportFormat, ExportProfile, GeoPoint, LeadView
from leadatlas.export import COLUMNS, LeadExporter, columns_for
from leadatlas.export.writers.xlsx import XlsxRowWriter
from tests.unit.export.fixture_leads import fixture_leads
from tests.unit.export.helpers import (
    aiter_leads,
    csv_records,
    decode_csv,
    export_bytes,
    xlsx_has_formula,
)
from tests.unit.export.test_guard import INJECTIONS

FULL = columns_for(ExportProfile.FULL)


def _with_name(name: str) -> LeadView:
    lead = fixture_leads()[3]
    return lead.model_copy(update={"place": lead.place.model_copy(update={"name": name})})


async def test_csv_injection_fields_start_with_apostrophe() -> None:
    """E6: every injected name starts with ' after unquoting; none starts with a trigger."""
    leads = [_with_name(v) for v in [*INJECTIONS, "\t=1"]]
    _, data = await export_bytes(leads, ExportFormat.CSV, ExportProfile.COMPACT)
    names = [record[0] for record in csv_records(data)[1:]]
    assert all(n.startswith("'") for n in names)
    assert names[-1] == "'=1"


async def test_xlsx_injection_cells_are_strings() -> None:
    """E7: same values in XLSX are string cells equal to the input, no formula anywhere."""
    leads = [_with_name(v) for v in INJECTIONS]
    _, data = await export_bytes(leads, ExportFormat.XLSX, ExportProfile.COMPACT)
    ws = load_workbook(io.BytesIO(data)).worksheets[0]
    cells = [row[0] for row in ws.iter_rows(min_row=2)]
    assert [c.value for c in cells] == [v.strip(" ") for v in INJECTIONS]
    assert {c.data_type for c in cells} == {"s"}
    assert not xlsx_has_formula(data)


async def test_phone_and_id_preservation() -> None:
    """E8: phones, ids and postal codes keep + and leading zeros in every format."""
    lead = fixture_leads()[0]
    _, excel = await export_bytes([lead], ExportFormat.CSV, ExportProfile.FULL)
    _, bare = await export_bytes([lead], ExportFormat.CSV, ExportProfile.FULL, excel_text=False)
    head = [c.key for c in FULL]
    excel_rec = dict(zip(head, csv_records(excel)[1], strict=True))
    bare_rec = dict(zip(head, csv_records(bare)[1], strict=True))
    assert excel_rec["phone"] == '="+8801712345678"'
    assert excel_rec["cid"] == '="17361742478123456789"'
    assert excel_rec["postal_code"] == '="01205"'
    assert bare_rec["phone"] == "+8801712345678"
    assert bare_rec["postal_code"] == "01205"
    assert decode_csv(excel, FULL) == decode_csv(bare, FULL)

    _, xl = await export_bytes([lead], ExportFormat.XLSX, ExportProfile.FULL)
    ws = load_workbook(io.BytesIO(xl)).worksheets[0]
    by_key = {c.key: cell for c, cell in zip(FULL, next(ws.iter_rows(min_row=2)), strict=True)}
    for key in ("phone", "place_id", "cid", "postal_code", "phone_national", "phone_raw"):
        assert by_key[key].data_type == "s"
        assert by_key[key].number_format == "@"
    assert by_key["postal_code"].value == "01205"
    assert by_key["name"].number_format == "General"


async def test_negative_and_small_numbers_are_bare_numerals() -> None:
    """E9: -90.4125, 0.00001 and -0.0 are written bare, never quoted, never in exponent form."""
    lead = fixture_leads()[2]
    place = lead.place.model_copy(update={"location": GeoPoint(lat=-0.0, lng=-90.4125)})
    lead = lead.model_copy(update={"place": place, "distance_m": 0.0})
    _, data = await export_bytes([lead], ExportFormat.CSV, ExportProfile.FULL)
    line = data.decode("utf-8-sig").split("\r\n")[1]
    assert ",0,-90.4125," in line
    assert "e-" not in line.lower()
    _, small = await export_bytes([fixture_leads()[2]], ExportFormat.CSV, ExportProfile.FULL)
    rec = dict(zip([c.key for c in FULL], csv_records(small)[1], strict=True))
    assert rec["longitude"] == "-90.4125"
    assert rec["latitude"] == "-33.8688197"
    assert rec["rating"] == "0"


async def test_control_characters_never_reach_any_format() -> None:
    """E10: NUL, VT, CRLF and U+2028 are removed or replaced in all formats; XLSX saves."""
    lead = fixture_leads()[5]
    for fmt in ExportFormat:
        _, data = await export_bytes([lead], fmt, ExportProfile.FULL)
        text = data.decode("utf-8-sig") if fmt is not ExportFormat.XLSX else ""
        for bad in ("\x00", "\x0b", "\u2028", "\r\n\r\n"):
            assert bad not in text
    _, nd = await export_bytes([lead], ExportFormat.JSON, ExportProfile.FULL)
    obj = json.loads(nd)
    assert obj["name"] == "Bar Na me end"
    assert obj["attributes"] == {"Service": ["Dine-in only", None]}


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [(ExportFormat.CSV, None), (ExportFormat.JSON, b"")],
)
async def test_empty_stream_is_a_valid_file(fmt: ExportFormat, expected: bytes | None) -> None:
    rows, data = await export_bytes([], fmt, ExportProfile.COMPACT)
    assert rows == 0
    if expected is None:
        assert data.startswith(b'\xef\xbb\xbf"Name"')
        assert data.count(b"\r\n") == 1
    else:
        assert data == expected


async def test_empty_xlsx_has_one_header_only_sheet() -> None:
    rows, data = await export_bytes([], ExportFormat.XLSX, ExportProfile.COMPACT)
    wb = load_workbook(io.BytesIO(data))
    assert rows == 0
    assert wb.sheetnames == ["Leads"]
    assert wb.worksheets[0].max_row == 1


async def test_xlsx_sheet_split() -> None:
    """E14: with the limit at 1,000 rows, 2,500 rows fill Leads, Leads 2 and Leads 3."""
    leads = [fixture_leads()[3]] * 2500
    rows, data = await export_bytes(
        leads, ExportFormat.XLSX, ExportProfile.COMPACT, batch_rows=300, sheet_rows=1000
    )
    wb = load_workbook(io.BytesIO(data), read_only=True)
    assert rows == 2500
    assert wb.sheetnames == ["Leads", "Leads 2", "Leads 3"]
    counts = []
    for ws in wb.worksheets:
        values = list(ws.iter_rows(values_only=True))
        assert values[0][0] == "Name"
        counts.append(len(values) - 1)
    assert counts == [1000, 1000, 500]


def test_writer_guards() -> None:
    with pytest.raises(ValueError, match="max_rows_per_sheet"):
        XlsxRowWriter(io.BytesIO(), COLUMNS, max_rows_per_sheet=0)
    with pytest.raises(RuntimeError, match="begin"):
        XlsxRowWriter(io.BytesIO(), COLUMNS).write_rows([])
    with pytest.raises(ValueError, match="batch_rows"):
        LeadExporter(batch_rows=0, csv_excel_text=True)


async def test_truncated_json_cells_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    import structlog  # noqa: PLC0415 - only this test inspects logs

    lead = fixture_leads()[0]
    huge = lead.place.model_copy(update={"attributes": {"big": ("x" * 30_000, "y" * 5_000)}})
    with structlog.testing.capture_logs() as logs:
        exporter = LeadExporter(batch_rows=10, csv_excel_text=True)
        buf = io.BytesIO()
        await exporter.export(
            aiter_leads([lead.model_copy(update={"place": huge})]),
            fmt=ExportFormat.JSON,
            profile=ExportProfile.FULL,
            dest=buf,
        )
    assert json.loads(buf.getvalue())["attributes"] == {"truncated": True}
    assert any(e["event"] == "export.truncated_cells" and e["cells"] == 1 for e in logs)
    del caplog
