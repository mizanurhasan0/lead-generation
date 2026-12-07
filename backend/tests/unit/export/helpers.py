"""Export helpers for the tests: run an export into bytes and decode each format back."""

import csv
import io
import json
import zipfile
from collections.abc import AsyncIterator, Iterable, Sequence
from typing import Any

from openpyxl import load_workbook

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export import (
    COLUMNS,
    Cell,
    ColType,
    ColumnDef,
    LeadExporter,
    Row,
    decode_csv_text,
)

TEXT_LIKE = {ColType.TEXT, ColType.URL, ColType.PHONE, ColType.ID, ColType.DATETIME}


async def aiter_leads(leads: Iterable[LeadView]) -> AsyncIterator[LeadView]:
    """An async stream over ``leads``."""
    for lead in leads:
        yield lead


async def export_bytes(  # noqa: PLR0913 - test helper mirrors the exporter's knobs
    leads: Iterable[LeadView],
    fmt: ExportFormat,
    profile: ExportProfile = ExportProfile.FULL,
    *,
    excel_text: bool = True,
    columns: tuple[ColumnDef, ...] = COLUMNS,
    batch_rows: int = 2,
    sheet_rows: int | None = None,
) -> tuple[int, bytes]:
    """Export ``leads`` into memory; returns (rows, file bytes)."""
    kwargs: dict[str, Any] = {} if sheet_rows is None else {"xlsx_max_rows_per_sheet": sheet_rows}
    exporter = LeadExporter(
        columns=columns, batch_rows=batch_rows, csv_excel_text=excel_text, **kwargs
    )
    buf = io.BytesIO()
    rows = await exporter.export(aiter_leads(leads), fmt=fmt, profile=profile, dest=buf)
    return rows, buf.getvalue()


def csv_records(data: bytes) -> list[list[str]]:
    """Parse CSV bytes (BOM checked) into records of raw unquoted fields."""
    assert data.startswith(b"\xef\xbb\xbf")
    text = data[3:].decode("utf-8")
    return list(csv.reader(io.StringIO(text, newline="")))


def _typed(col: ColumnDef, text: str) -> Cell:
    if col.type is ColType.LIST:
        return tuple(text.split("; "))
    if col.type is ColType.JSON:
        decoded: Cell = json.loads(text)
        return decoded
    return text


def decode_csv(data: bytes, cols: Sequence[ColumnDef]) -> list[Row]:
    """CSV bytes back to canonical rows (empty unquoted field = ``None``)."""
    raw_lines = data[3:].decode("utf-8").split("\r\n")
    records = csv_records(data)[1:]
    rows: list[Row] = []
    for line, record in zip(raw_lines[1:], records, strict=False):
        quoted = _quoted_flags(line, len(cols))
        cells: list[Cell] = []
        for col, field, was_quoted in zip(cols, record, quoted, strict=True):
            cells.append(_decode_field(col, field, was_quoted=was_quoted))
        rows.append(tuple(cells))
    return rows


def _decode_field(col: ColumnDef, field: str, *, was_quoted: bool) -> Cell:
    if not was_quoted and field == "":
        return None
    if col.type is ColType.INT:
        return int(field)
    if col.type is ColType.FLOAT:
        return float(field)
    if col.type is ColType.BOOL:
        return field == "true"
    return _typed(col, decode_csv_text(field))


def _quoted_flags(line: str, count: int) -> list[bool]:
    """For each field of one CSV record line, whether it was enclosed in quotes."""
    flags: list[bool] = []
    i, n = 0, len(line)
    while len(flags) < count:
        if i < n and line[i] == '"':
            flags.append(True)
            i += 1
            while i < n:
                if line[i] == '"' and i + 1 < n and line[i + 1] == '"':
                    i += 2
                elif line[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
        else:
            flags.append(False)
            while i < n and line[i] != ",":
                i += 1
        i += 1  # skip the delimiter
    return flags


def decode_ndjson(data: bytes, cols: Sequence[ColumnDef]) -> list[Row]:
    """NDJSON bytes back to canonical rows."""
    rows: list[Row] = []
    for line in data.decode("utf-8").splitlines():
        obj = json.loads(line)
        assert list(obj) == [c.key for c in cols]
        rows.append(tuple(tuple(v) if isinstance(v, list) and c.type is ColType.LIST else v
                          for c, v in zip(cols, obj.values(), strict=True)))  # fmt: skip
    return rows


def decode_xlsx(data: bytes, cols: Sequence[ColumnDef]) -> list[Row]:
    """XLSX bytes (every sheet, headers skipped) back to canonical rows."""
    wb = load_workbook(io.BytesIO(data))
    rows: list[Row] = []
    for ws in wb.worksheets:
        for values in ws.iter_rows(min_row=2, values_only=True):
            cells: list[Cell] = []
            for col, value in zip(cols, values, strict=True):
                if value is None or col.type in {ColType.INT, ColType.FLOAT, ColType.BOOL}:
                    cells.append(value)  # type: ignore[arg-type]  # openpyxl cell values
                else:
                    cells.append(_typed(col, str(value)))
            rows.append(tuple(cells))
    return rows


def xlsx_dump(data: bytes) -> dict[str, Any]:
    """A JSON-able dump of every sheet: name, freeze pane and (value, type, format) per cell."""
    wb = load_workbook(io.BytesIO(data))
    sheets = []
    for ws in wb.worksheets:
        cells = [
            [[c.value, c.data_type, c.number_format, bool(c.font.b)] for c in row]
            for row in ws.iter_rows()
        ]
        widths = {k: v.width for k, v in sorted(ws.column_dimensions.items()) if v.width}
        sheets.append(
            {"name": ws.title, "freeze_panes": ws.freeze_panes, "widths": widths, "rows": cells}
        )
    return {"sheets": sheets}


def xlsx_has_formula(data: bytes) -> bool:
    """Whether any sheet XML contains an ``<f>`` element."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return any(
            b"<f>" in zf.read(n) or b"<f " in zf.read(n)
            for n in zf.namelist()
            if n.startswith("xl/worksheets/")
        )


def dump_text(dump: dict[str, Any]) -> str:
    """The cell dump as JSON text with one row per line (stable, reviewable golden files)."""
    out = ['{"sheets": [']
    for i, sheet in enumerate(dump["sheets"]):
        head = {k: v for k, v in sheet.items() if k != "rows"}
        out.append(" " + json.dumps(head, ensure_ascii=False)[:-1] + ', "rows": [')
        rows = [json.dumps(r, ensure_ascii=False) for r in sheet["rows"]]
        out.append(",\n".join("  " + r for r in rows))
        out.append(" ]}" + ("," if i < len(dump["sheets"]) - 1 else ""))
    out.append("]}")
    return "\n".join(out) + "\n"
