"""CSV writer (07-export-cli.md section 3.1): UTF-8 with BOM, RFC 4180, CRLF, quoted text cells.

The field encoder is written by hand rather than relying on ``csv`` quoting modes, so every text
cell is quoted whatever the reader, and numbers are never quoted.
"""

from collections.abc import Sequence
from typing import BinaryIO, Final

from leadatlas.export.columns import ColumnDef
from leadatlas.export.guard import encode_csv_text
from leadatlas.export.values import Cell, ColType, Row, format_float
from leadatlas.export.writers.base import text_of

BOM: Final = b"\xef\xbb\xbf"
RECORD_END: Final = "\r\n"
DELIMITER: Final = ","


def quote(content: str) -> str:
    """One RFC 4180 quoted field; an embedded quote is doubled."""
    return '"' + content.replace('"', '""') + '"'


class CsvRowWriter:
    """Writes canonical rows as CSV into a binary destination."""

    def __init__(self, dest: BinaryIO, columns: Sequence[ColumnDef], *, excel_text: bool) -> None:
        self._dest = dest
        self._columns = tuple(columns)
        self._excel_text = excel_text

    def _text(self, s: str) -> str:
        return quote(encode_csv_text(s, excel_text=self._excel_text))

    def _field(self, col: ColumnDef, value: Cell) -> str:
        if value is None:
            return ""
        if col.type is ColType.INT and isinstance(value, int):
            return str(value)
        if col.type is ColType.FLOAT and isinstance(value, float):
            return format_float(value, col.decimals)
        if col.type is ColType.BOOL:
            return quote("true" if value else "false")
        return self._text(text_of(col.type, value))

    def begin(self) -> None:
        """Write the BOM and the header record."""
        header = DELIMITER.join(self._text(col.header) for col in self._columns)
        self._dest.write(BOM + (header + RECORD_END).encode("utf-8"))

    def write_rows(self, rows: Sequence[Row]) -> None:
        """Encode one batch; every record ends with CRLF."""
        cols = self._columns
        lines = [
            DELIMITER.join(self._field(c, v) for c, v in zip(cols, row, strict=True)) + RECORD_END
            for row in rows
        ]
        self._dest.write("".join(lines).encode("utf-8"))

    def end(self) -> None:
        """Nothing follows the last record."""
