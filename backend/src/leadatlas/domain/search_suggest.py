"""Ways to finish the word being typed into the lead search: an area or a kind of business.

"gul" suggests Gulshan, "mirpur 1" suggests Mirpur 1, 10, 11 and on, "phar" suggests pharmacy,
"ফার্ম" suggests ফার্মেসি. Only the last word or two are completed; the rest of the line is kept as
typed. Pure text: no database, so it answers on every key press.
"""

from typing import Final

from leadatlas.domain.base import DomainModel
from leadatlas.domain.category_search import KIND_PHRASES
from leadatlas.domain.dhaka_areas import AREAS
from leadatlas.domain.typed_text import normal

MAX_SUGGESTIONS: Final = 8
_MIN_TYPED: Final = 2
_TAIL_WORDS: Final = (2, 1)


class Suggestion(DomainModel):
    """``label`` to show; ``line`` is the whole search with the last words finished."""

    label: str
    kind: str
    line: str


def _area_names() -> tuple[tuple[str, str], ...]:
    """(alias as typed, how it is shown), Latin aliases shown by the area's own name."""
    pairs: dict[str, str] = {}
    for area in AREAS:
        for alias in area.aliases:
            text = " ".join(alias)
            pairs.setdefault(text, area.name if text.isascii() else text)
    return tuple(pairs.items())


_AREA_NAMES: Final = _area_names()
_KINDS: Final = tuple((phrase, phrase) for phrase in KIND_PHRASES)


def _finish(head: str, shown: str) -> str:
    return f"{head} {shown} ".lstrip()


def suggest(line: str) -> tuple[Suggestion, ...]:
    """Areas, then kinds, whose name starts with the last word or two of ``line``.

    Nothing is suggested after a space (the word is finished) or for one letter.
    """
    if not line.strip() or line[-1].isspace():
        return ()
    tokens = line.split()
    found: dict[str, Suggestion] = {}
    for size in _TAIL_WORDS:
        if size > len(tokens):
            continue
        tail = normal(" ".join(tokens[-size:]))
        if len(tail) < _MIN_TYPED:
            continue
        head = " ".join(tokens[:-size])
        for kind, names in (("area", _AREA_NAMES), ("kind", _KINDS)):
            for typed, shown in names:
                if typed.startswith(tail) and typed != tail and shown not in found:
                    found[shown] = Suggestion(label=shown, kind=kind, line=_finish(head, shown))
    ranked = sorted(found.values(), key=lambda s: (s.kind != "area", len(s.label), s.label))
    return tuple(ranked[:MAX_SUGGESTIONS])
