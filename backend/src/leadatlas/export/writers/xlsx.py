"""XLSX writer (07-export-cli.md section 4): openpyxl write-only mode, text forced to string.

No formulas, hyperlinks, comments, images, defined names, autofilter or data validation are
emitted. A value that starts with ``=`` is stored as an inline string, never as a formula.
"""

from collections.abc import Sequence
from typing import BinaryIO, Final

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet._write_only import WriteOnlyWorksheet

from leadatlas.export.columns import ColumnDef
from leadatlas.export.values import Cell, ColType, Row
from leadatlas.export.writers.base import text_of

SHEET_MAX_DATA_ROWS: Final = 1_048_575
"""Excel's 1,048,576 rows per sheet minus the header row."""

SHEET_TITLE: Final = "Leads"
FREEZE_AT: Final = "A2"
TEXT_FORMAT: Final = "@"
STRING_TYPE: Final = "s"

COLUMN_WIDTH: Final[dict[ColType, int]] = {
    ColType.INT: 10,
    ColType.FLOAT: 10,
    ColType.BOOL: 10,
    ColType.PHONE: 22,
    ColType.ID: 22,
    ColType.DATETIME: 22,
    ColType.TEXT: 28,
    ColType.LIST: 28,
    ColType.URL: 40,
    ColType.JSON: 50,
}
_NATIVE: Final = frozenset({ColType.INT, ColType.FLOAT, ColType.BOOL})
_TEXT_FORMATTED: Final = frozenset({ColType.PHONE, ColType.ID})


class XlsxRowWriter:
    """Writes canonical rows into a streamed workbook; a full sheet continues on the next one."""

    def __init__(
        self,
        dest: BinaryIO,
        columns: Sequence[ColumnDef],
        *,
        max_rows_per_sheet: int = SHEET_MAX_DATA_ROWS,
    ) -> None:
        if max_rows_per_sheet < 1:
            msg = "max_rows_per_sheet must be at least 1"
            raise ValueError(msg)
        self._dest = dest
        self._columns = tuple(columns)
        self._limit = max_rows_per_sheet
        self._wb = Workbook(write_only=True)
        self._bold = Font(bold=True)
        self._sheet: WriteOnlyWorksheet | None = None
        self._sheets = 0
        self._rows_in_sheet = 0

    def _new_sheet(self) -> WriteOnlyWorksheet:
        self._sheets += 1
        title = SHEET_TITLE if self._sheets == 1 else f"{SHEET_TITLE} {self._sheets}"
        ws: WriteOnlyWorksheet = self._wb.create_sheet(title)
        # Write-only sheets need panes and widths before the first row is appended.
        ws.freeze_panes = FREEZE_AT
        for index, col in enumerate(self._columns, start=1):
            # The write-only sheet has column_dimensions at runtime; the stubs omit it.
            dims = ws.column_dimensions  # type: ignore[attr-defined]
            dims[get_column_letter(index)].width = COLUMN_WIDTH[col.type]
        header = []
        for col in self._columns:
            cell = WriteOnlyCell(ws, value=col.header)
            cell.data_type = STRING_TYPE
            cell.font = self._bold
            header.append(cell)
        ws.append(header)
        self._rows_in_sheet = 0
        return ws

    def _cell(self, ws: WriteOnlyWorksheet, col: ColumnDef, value: Cell) -> object:
        if value is None or col.type in _NATIVE:
            return value
        cell = WriteOnlyCell(ws, value=text_of(col.type, value))
        # Assigning a str starting with "=" makes openpyxl infer a formula; force text.
        cell.data_type = STRING_TYPE
        if col.type in _TEXT_FORMATTED:
            cell.number_format = TEXT_FORMAT
        return cell

    def begin(self) -> None:
        """Open the first sheet with its header, so an empty export has one header-only sheet."""
        self._sheet = self._new_sheet()

    def write_rows(self, rows: Sequence[Row]) -> None:
        """Append rows, opening ``Leads 2``, ``Leads 3`` … when a sheet is full."""
        ws = self._sheet
        if ws is None:
            msg = "begin() must be called before write_rows()"
            raise RuntimeError(msg)
        cols = self._columns
        for row in rows:
            if self._rows_in_sheet >= self._limit:
                ws = self._sheet = self._new_sheet()
            ws.append([self._cell(ws, c, v) for c, v in zip(cols, row, strict=True)])
            self._rows_in_sheet += 1

    def end(self) -> None:
        """Save the workbook into the destination (CPU bound; runs in the exporter's thread)."""
        self._wb.save(self._dest)
