"""CSV formula-injection guard and Excel text preservation (07-export-cli.md section 3.2).

Applied to every CSV text cell after cleaning. Inputs are already capped at ``TEXT_CAP`` by
``clean_text``, and every pattern is anchored with bounded quantifiers, so each check is linear
in the cell length.
"""

import re
from typing import Final

from leadatlas.export.values import cut_text

DIGITY_MAX_LEN: Final = 254
"""Longest numeric-looking text wrapped as a formula literal (Excel allows 255 characters)."""

DIGITY_RE: Final = re.compile(r"[+]?[0-9][0-9 ()./;+\-]{0,253}", re.ASCII)
"""Digits plus phone punctuation only: phones, CIDs, postal codes, ``24/7``."""

TRIGGERS: Final = frozenset("=+-@\t\r\n\uff1d\uff0b\uff0d\uff20")
"""First characters a spreadsheet may read as a formula, including full-width ``= + - @``."""

DDE_RE: Final = re.compile(r"[\s=+\-@]*[A-Za-z][A-Za-z0-9_.]{0,31}\|[^|\r\n]{0,200}!\S", re.ASCII)
"""A DDE call shape ``app|topic!item``, optionally after trigger characters."""

_LEADING_BLANKS: Final = " \u00a0"
_APOSTROPHE: Final = "'"
_WRAP_OPEN: Final = '="'
_WRAP_CLOSE: Final = '"'


def _is_guarded(s: str) -> bool:
    first = s.lstrip(_LEADING_BLANKS)[:1]
    return first in TRIGGERS or DDE_RE.match(s) is not None


def encode_csv_text(s: str, *, excel_text: bool) -> str:
    """Return the unquoted CSV field content for the cleaned text ``s``.

    Numeric-looking text becomes the text formula ``="…"`` when ``excel_text`` is set (else it
    is written bare); text that could be read as a formula or DDE call gets one leading
    apostrophe; anything else is unchanged. The field never exceeds Excel's cell limit: guarded
    text is cut to ``TEXT_CAP`` first, so the apostrophe still fits (canonical text already is).
    """
    if DIGITY_RE.fullmatch(s):
        return f"{_WRAP_OPEN}{s}{_WRAP_CLOSE}" if excel_text else s
    if _is_guarded(s):
        return _APOSTROPHE + cut_text(s)
    return s


def decode_csv_text(field: str) -> str:
    """Reverse ``encode_csv_text`` for an unquoted CSV field.

    A full ``="…"`` wrapper is removed; otherwise one leading apostrophe is removed when the
    rest would have been guarded. Accepted ambiguity: an original value that itself starts with
    an apostrophe followed by a trigger character loses that apostrophe.
    """
    wrapped = (
        len(field) >= len(_WRAP_OPEN) + len(_WRAP_CLOSE)
        and field.startswith(_WRAP_OPEN)
        and field.endswith(_WRAP_CLOSE)
    )
    if wrapped:
        inner = field[len(_WRAP_OPEN) : -len(_WRAP_CLOSE)]
        if DIGITY_RE.fullmatch(inner):
            return inner
    if field.startswith(_APOSTROPHE) and _is_guarded(field[1:]):
        return field[1:]
    return field
