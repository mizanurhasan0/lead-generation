"""Reading the files the product writes: the rows of a CSV, XLSX or NDJSON export.

Every reader keys a row by the column ``key`` of the export registry (07 section 2.4): CSV and
XLSX carry the human headers, NDJSON the keys. CSV cells are decoded with the product's own
``decode_csv_text`` (numeric-looking text is stored as ``="..."`` for spreadsheets), so the three
readers give the same values.
"""

import csv
import io
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from openpyxl import load_workbook

from leadatlas.domain import JsonValue
from leadatlas.export import COLUMNS, decode_csv_text

Row = Mapping[str, object]
"""One exported lead: column key to value (``None`` for an unknown value)."""

KEY_OF_HEADER = {column.header: column.key for column in COLUMNS}


def keyed(cells: Mapping[object, object]) -> dict[str, object]:
    """The same cells keyed by column key (a header becomes its key; a key stays)."""
    return {KEY_OF_HEADER.get(str(key), str(key)): value for key, value in cells.items()}


def csv_rows(path: Path) -> list[dict[str, str]]:
    """The data rows of a CSV export (its byte-order mark and quoting removed)."""
    reader = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    rows = []
    for row in reader:
        cells = {key: decode_csv_text(value or "") for key, value in row.items() if key is not None}
        rows.append({str(key): str(value) for key, value in keyed(cells).items()})
    return rows


def xlsx_rows(path: Path) -> list[Row]:
    """The data rows of the first sheet of an XLSX export.

    The file is written without a sheet dimension, so a reader sees each row only up to its
    last non-empty cell; missing cells are unknown values.
    """
    rows: list[Row] = []
    with path.open("rb") as stream:
        workbook = load_workbook(stream, read_only=True)
        try:
            lines = workbook.worksheets[0].iter_rows(values_only=True)
            header = list(next(lines, ()))
            width = len(header)
            rows = [keyed(dict(zip(header, _padded(line, width), strict=True))) for line in lines]
        finally:
            workbook.close()
    return rows


def _padded(line: tuple[object, ...], width: int) -> tuple[object, ...]:
    """``line`` grown to ``width`` cells with unknown values."""
    return line if len(line) >= width else (*line, *(None for _ in range(width - len(line))))


def ndjson_rows(path: Path) -> list[dict[str, JsonValue]]:
    """The objects of an NDJSON export, one per line."""
    text = path.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in text.splitlines() if line]
    return [row for row in rows if isinstance(row, dict)]


def column(rows: Sequence[Row], key: str) -> list[str]:
    """The values of one column as text; an empty cell (unknown) is ``""``."""
    return ["" if row.get(key) is None else str(row[key]) for row in rows]


def texts(rows: Sequence[Row], keys: Sequence[str]) -> set[str]:
    """Every non-empty value of the columns ``keys``, over all rows."""
    return {text for key in keys for text in column(rows, key) if text}
