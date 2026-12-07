"""``build_row``: one ``LeadView`` to one row of canonical, already cleaned values (07 §1, §2)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from leadatlas.domain import JsonValue, LeadView
from leadatlas.export.columns import ColumnDef
from leadatlas.export.values import (
    TEXT_CAP,
    TEXT_TYPES,
    Cell,
    CellCounter,
    CellValue,
    ColType,
    Row,
    canonical_float,
    clean_json,
    clean_list,
    clean_text,
    format_datetime,
    json_text,
    truncated_json,
)


@dataclass(slots=True)
class TruncationCounter:
    """Counts cells cut to ``TEXT_CAP``: JSON cells replaced by ``{"truncated": true}`` and lists
    that dropped items."""

    cells: int = 0


def _type_error(col: ColumnDef, value: object) -> TypeError:
    return TypeError(f"column {col.key} ({col.type}) got {type(value).__name__}")


def _json_cell(value: CellValue, col: ColumnDef, counter: CellCounter | None) -> Cell:
    if isinstance(value, datetime | tuple):
        raise _type_error(col, value)
    cleaned = clean_json(value)
    if isinstance(cleaned, Mapping | list) and not cleaned:
        return None
    if cleaned is not None and len(json_text(cleaned)) > TEXT_CAP:
        if counter is not None:
            counter.cells += 1
        return truncated_json()
    return cleaned


def _scalar_cell(col: ColumnDef, value: CellValue, counter: CellCounter | None) -> Cell:
    kind = col.type
    if kind in TEXT_TYPES and isinstance(value, str):
        return clean_text(value)
    if kind is ColType.BOOL and isinstance(value, bool):
        return value
    if kind is ColType.INT and isinstance(value, int) and not isinstance(value, bool):
        return value
    if kind is ColType.FLOAT and isinstance(value, int | float) and not isinstance(value, bool):
        return canonical_float(float(value), col.decimals)
    if kind is ColType.DATETIME and isinstance(value, datetime):
        return format_datetime(value)
    if kind is ColType.LIST and isinstance(value, tuple):
        return clean_list(value, counter)
    raise _type_error(col, value)


def canonical_cell(col: ColumnDef, value: CellValue, counter: CellCounter | None = None) -> Cell:
    """The canonical value of ``value`` for ``col`` (07 §2 type table); a wrong type raises.

    A cell cut to ``TEXT_CAP`` is added to ``counter`` when one is given.
    """
    if value is None:
        return None
    if col.type is ColType.JSON:
        return _json_cell(value, col, counter)
    return _scalar_cell(col, value, counter)


def build_row(
    lead: LeadView, columns: Sequence[ColumnDef], counter: CellCounter | None = None
) -> Row:
    """Every column's canonical value for ``lead``, in column order.

    A getter that raises, or returns a value of the wrong type, is a bug: the exception
    propagates so the export fails instead of skipping the row.
    """
    return tuple(canonical_cell(col, col.getter(lead), counter) for col in columns)


def row_object(columns: Sequence[ColumnDef], row: Row) -> dict[str, JsonValue]:
    """The row as a JSON object keyed by column ``key`` (NDJSON shape, 07 §5)."""
    return {
        col.key: (list(v) if isinstance(v, tuple) else v)
        for col, v in zip(columns, row, strict=True)
    }
