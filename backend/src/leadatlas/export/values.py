"""Text cleaning and canonical cell values (07-export-cli.md sections 2 and 2.3).

Every string that reaches a writer has passed ``clean_text`` exactly once, inside
``canonical_cell``. The writers only encode canonical values, so the three formats always
carry the same characters.
"""

import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, Protocol

from leadatlas.domain import JsonValue

EXCEL_CELL_LIMIT: Final = 32_767
"""Maximum characters in one Excel cell (Excel specifications and limits)."""

TEXT_CAP: Final = EXCEL_CELL_LIMIT - 1
"""The one length cap of every text-like cell (text, joined list, JSON text): 32,766.

One character below the Excel limit, so the CSV guard's apostrophe still fits. Because the cap
is applied to canonical values in ``build_row``, CSV, XLSX and NDJSON carry the same text and
no writer ever truncates.
"""

ELLIPSIS: Final = "…"
LIST_SEPARATOR: Final = "; "
TRUNCATED_JSON_KEY: Final = "truncated"

# Step 1 of 2.3: characters that become one space.
_TO_SPACE = "\t\x0b\x0c\x85\u2028\u2029\r\n"
# Step 2 of 2.3: C0 and C1 controls, the two non-characters and every surrogate code point
# (a Python ``str`` holds code points, so any surrogate in it is unpaired).
_DELETED = [
    *range(0x00, 0x20),
    *range(0x7F, 0xA0),
    0xFFFE,
    0xFFFF,
    *range(0xD800, 0xE000),
]
_TABLE: Final[dict[int, str | None]] = dict.fromkeys(_DELETED) | {ord(ch): " " for ch in _TO_SPACE}
_SPACES = re.compile(" {2,}")


class ColType(StrEnum):
    """How a column's value is typed, cleaned and encoded."""

    TEXT = "text"
    URL = "url"
    PHONE = "phone"
    ID = "id"
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    DATETIME = "datetime"
    LIST = "list"
    JSON = "json"


TEXT_TYPES: Final = frozenset({ColType.TEXT, ColType.URL, ColType.PHONE, ColType.ID})
"""Types whose canonical value is a plain string."""

type CellValue = str | int | float | bool | datetime | tuple[str, ...] | JsonValue | None
"""What a column getter returns."""

type Cell = str | int | float | bool | tuple[str, ...] | JsonValue | None
"""A canonical cell value: what every writer encodes and every decoder must return."""

type Row = tuple[Cell, ...]


class CellCounter(Protocol):
    """Counts cells that were cut to fit ``TEXT_CAP``; ``rows.TruncationCounter`` is the one
    the exporter passes so that it can log the total."""

    cells: int


def cut_text(s: str) -> str:
    """``s`` cut to ``TEXT_CAP`` characters, the last one an ellipsis; unchanged if it fits.

    The one cut of every text-like cell (07 §2.3 step 4, lowered by one for the CSV guard).
    """
    if len(s) > TEXT_CAP:
        return s[: TEXT_CAP - 1] + ELLIPSIS
    return s


def clean_text(s: str) -> str | None:
    """Return ``s`` without control characters, line breaks or runs of spaces; ``None`` if empty.

    Line and tab characters become a space, other controls, non-characters and surrogates are
    deleted, spaces are collapsed and stripped, and the result is cut to ``TEXT_CAP``.
    """
    out = s.translate(_TABLE)
    if "  " in out:
        out = _SPACES.sub(" ", out)
    out = cut_text(out.strip(" "))
    return out or None


def json_text(value: JsonValue) -> str:
    """Compact JSON text of a canonical JSON value, key order kept, non-ASCII kept."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def format_datetime(value: datetime) -> str:
    """UTC, seconds precision: ``YYYY-MM-DDTHH:MM:SSZ``; a naive ``value`` is a ``ValueError``.

    ``astimezone`` would read a naive value as the machine's local time.
    """
    if value.utcoffset() is None:
        msg = "datetime has no timezone"
        raise ValueError(msg)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_float(value: float, decimals: int | None) -> float | None:
    """``round(value, decimals)``; non-finite values are unknown and ``-0.0`` becomes ``0.0``."""
    if not math.isfinite(value):
        return None
    rounded = round(value, decimals) if decimals is not None else value
    return 0.0 if rounded == 0 else rounded


def format_float(value: float, decimals: int | None) -> str:
    """Fixed-point text without trailing zeros or exponent; ``-0`` becomes ``0``."""
    text = f"{value:.{decimals}f}" if decimals is not None else _plain_repr(value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _plain_repr(value: float) -> str:
    text = repr(value)
    if "e" in text or "E" in text:
        # Enough digits for any double without falling back to exponent notation.
        text = f"{value:.17f}"
    return text


def clean_list(items: Sequence[str], counter: CellCounter | None = None) -> tuple[str, ...] | None:
    """Clean each item, drop empty ones and replace the list separator's ``;`` with ``,``.

    Items are kept whole: once the joined text (items separated by ``"; "``) would exceed
    ``TEXT_CAP``, the remaining items are dropped. A list that loses items is counted as one
    cut cell, so the exporter logs it instead of truncating silently.
    """
    cleaned: list[str] = []
    length = 0
    for item in items:
        text = clean_text(item)
        if text is None:
            continue
        extra = len(text) + (len(LIST_SEPARATOR) if cleaned else 0)
        if length + extra > TEXT_CAP:
            if counter is not None:
                counter.cells += 1
            break
        cleaned.append(text.replace(";", ","))
        length += extra
    return tuple(cleaned) or None


def clean_json(value: JsonValue) -> JsonValue:
    """Clean every string leaf and key; a key that cleans to nothing drops its entry."""
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return canonical_float(value, None)
    if isinstance(value, Mapping):
        out: dict[str, JsonValue] = {}
        for key, item in value.items():
            clean_key = clean_text(key)
            if clean_key is not None:
                out[clean_key] = clean_json(item)
        return out
    if value is None:
        return None
    return [clean_json(item) for item in value]


def truncated_json() -> dict[str, JsonValue]:
    """The value of a JSON cell whose text exceeded the Excel cell limit."""
    return {TRUNCATED_JSON_KEY: True}
