"""``LeadExporter``: streams leads through ``build_row`` into one writer (07 §6.1).

Memory is O(``batch_rows``) whatever the stream length; there is no row cap.
"""

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import BinaryIO

import structlog

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export.columns import COLUMNS, ColumnDef, select_columns
from leadatlas.export.rows import TruncationCounter, build_row
from leadatlas.export.values import Row
from leadatlas.export.writers.base import RowWriter
from leadatlas.export.writers.csv import CsvRowWriter
from leadatlas.export.writers.ndjson import NdjsonRowWriter
from leadatlas.export.writers.xlsx import SHEET_MAX_DATA_ROWS, XlsxRowWriter

_log = structlog.get_logger(__name__)


class LeadExporter:
    """Implements the ``Exporter`` port for CSV, XLSX and NDJSON."""

    def __init__(
        self,
        *,
        columns: tuple[ColumnDef, ...] = COLUMNS,
        batch_rows: int,
        csv_excel_text: bool,
        xlsx_max_rows_per_sheet: int = SHEET_MAX_DATA_ROWS,
    ) -> None:
        if batch_rows < 1:
            msg = "batch_rows must be at least 1"
            raise ValueError(msg)
        self._columns = columns
        self._batch_rows = batch_rows
        self._excel_text = csv_excel_text
        self._sheet_rows = xlsx_max_rows_per_sheet

    def _writer(self, fmt: ExportFormat, cols: Sequence[ColumnDef], dest: BinaryIO) -> RowWriter:
        if fmt is ExportFormat.CSV:
            return CsvRowWriter(dest, cols, excel_text=self._excel_text)
        if fmt is ExportFormat.XLSX:
            return XlsxRowWriter(dest, cols, max_rows_per_sheet=self._sheet_rows)
        return NdjsonRowWriter(dest, cols)

    async def export(
        self,
        leads: AsyncIterator[LeadView],
        *,
        fmt: ExportFormat,
        profile: ExportProfile,
        dest: BinaryIO,
    ) -> int:
        """Write every lead the iterator yields to ``dest``; return the number of rows.

        An empty stream is a valid export (CSV: BOM and header; XLSX: one header-only sheet;
        NDJSON: empty). Any getter or writer exception propagates.
        """
        cols = select_columns(self._columns, profile)
        writer = self._writer(fmt, cols, dest)
        counter = TruncationCounter()
        await asyncio.to_thread(writer.begin)
        rows = 0
        buffer: list[Row] = []
        async for lead in leads:
            buffer.append(build_row(lead, cols, counter))
            if len(buffer) >= self._batch_rows:
                await asyncio.to_thread(writer.write_rows, buffer)
                rows += len(buffer)
                buffer = []
        if buffer:
            await asyncio.to_thread(writer.write_rows, buffer)
            rows += len(buffer)
        await asyncio.to_thread(writer.end)
        if counter.cells:
            _log.warning("export.truncated_cells", cells=counter.cells, fmt=fmt.value)
        return rows
