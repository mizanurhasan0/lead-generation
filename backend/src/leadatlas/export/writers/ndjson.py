"""NDJSON writer (07-export-cli.md section 5): one JSON object per lead, ``\\n`` terminated."""

import json
from collections.abc import Sequence
from typing import BinaryIO, Final

from leadatlas.export.columns import ColumnDef
from leadatlas.export.rows import row_object
from leadatlas.export.values import Row

MEDIA_TYPE: Final = "application/x-ndjson"


class NdjsonRowWriter:
    """Writes canonical rows as NDJSON: UTF-8, no BOM, every profile key present (``null``)."""

    def __init__(self, dest: BinaryIO, columns: Sequence[ColumnDef]) -> None:
        self._dest = dest
        self._columns = tuple(columns)

    def begin(self) -> None:
        """NDJSON has no preamble; an empty export is an empty file."""

    def write_rows(self, rows: Sequence[Row]) -> None:
        """One line per row, keys in registry order."""
        lines = [
            json.dumps(
                row_object(self._columns, row),
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
            for row in rows
        ]
        self._dest.write("".join(lines).encode("utf-8"))

    def end(self) -> None:
        """Nothing follows the last line."""
