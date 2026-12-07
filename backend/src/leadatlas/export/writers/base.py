"""The ``RowWriter`` protocol and the text form shared by the CSV and XLSX writers."""

from collections.abc import Sequence
from typing import Protocol

from leadatlas.export.values import LIST_SEPARATOR, Cell, ColType, Row, json_text


class RowWriter(Protocol):
    """Encodes canonical rows into one file format. Synchronous; the exporter runs it in a thread.

    ``begin`` writes anything that precedes the rows (BOM, header), ``write_rows`` encodes one
    batch, ``end`` finalises the file. A writer never reads a ``LeadView``.
    """

    def begin(self) -> None:
        """Write the file preamble."""

    def write_rows(self, rows: Sequence[Row]) -> None:
        """Encode ``rows`` in order."""

    def end(self) -> None:
        """Finish the file; ``dest`` stays open (the caller owns it)."""


def text_of(col_type: ColType, value: Cell) -> str:
    """The text of a non-``None`` text-like cell before any CSV guard.

    ``LIST`` items are joined with ``"; "`` and ``JSON`` is compact JSON text; strings (text,
    URL, phone, id and the canonical datetime text) are returned unchanged.
    """
    if col_type is ColType.LIST and isinstance(value, tuple):
        return LIST_SEPARATOR.join(value)
    if col_type is ColType.JSON:
        return json_text(value)
    if isinstance(value, str):
        return value
    msg = f"{col_type} cell holds {type(value).__name__}"
    raise TypeError(msg)
