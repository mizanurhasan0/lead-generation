"""The parts every reader of a typed search line shares: its words, and what was found in them.

``search_intent`` runs the readers; ``search_filters`` holds the readers for limits such as a
minimum rating. Both mark the words they use, so no word is read twice.
"""

from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Final

from leadatlas.domain.base import DomainModel
from leadatlas.domain.typed_text import normal, words

MAX_WORDS: Final = 24


class IntentPart(StrEnum):
    """What one understood piece of the line sets; the page shows them in this order."""

    KIND = "kind"
    NAME = "name"
    AREA = "area"
    WEBSITE = "website"
    PHONE = "phone"
    EMAIL = "email"
    MOBILE = "mobile"
    SOCIAL = "social"
    RATING = "rating"
    REVIEWS = "reviews"
    EXCLUDE = "exclude"
    ORDER = "order"


class Understood(DomainModel):
    """One piece of the line as it was read: ``label`` for people, ``typed`` as written."""

    part: IntentPart
    label: str
    typed: str


def word_set(text: str) -> frozenset[str]:
    """The space-separated words of ``text``, spelt as ``normal`` spells them."""
    return frozenset(normal(word) for word in text.split())


# Qualifiers, English, Banglish (Bangla in Latin letters) and Bangla.
NEGATIVE: Final = word_set(
    "no not without none non missing nai nei nay nahi nae chara chhara sara নাই নেই ছাড়া নি"
)
POSITIVE: Final = word_set(
    "with has have having ache ase aache achhe ace soho wala wale আছে সহ ওয়ালা"
)
LINKING: Final = word_set(
    "jader jar jara jegular jeta emon such that which who whose any own their er r but kintu "
    "যাদের যার যারা এমন কিন্তু এর"
)
JOINING: Final = word_set("and or ও এবং")
QUALIFYING: Final = NEGATIVE | POSITIVE | LINKING


class Word:
    """One word of the line: as typed, as read, and whether a rule has used it."""

    __slots__ = ("read", "segment", "typed", "used")

    def __init__(self, typed: str, segment: int) -> None:
        self.typed = typed
        self.read = typed
        self.segment = segment
        self.used = False


class Reading:
    """The line being read and what has been found in it so far."""

    def __init__(self, line: str) -> None:
        self.words = split_line(line)
        self.fields: dict[str, object] = {}
        self.understood: list[Understood] = []
        self.ignored: list[str] = []

    def free(self, among: frozenset[str]) -> list[Word]:
        """Unused words that read as one of ``among``."""
        return [w for w in self.words if not w.used and w.read in among]

    def take(self, taken: Iterable[Word]) -> str:
        """Mark ``taken`` used; the words as typed, in line order."""
        chosen = sorted(set(taken), key=self.words.index)
        for word in chosen:
            word.used = True
        return " ".join(w.typed for w in chosen)

    def found(self, part: IntentPart, label: str, typed: str) -> None:
        """Report one understood piece."""
        self.understood.append(Understood(part=part, label=label, typed=typed))

    def sorted_understood(self) -> tuple[Understood, ...]:
        """What was understood, in the order of ``IntentPart``."""
        order = {part: i for i, part in enumerate(IntentPart)}
        return tuple(sorted(self.understood, key=lambda u: order[u.part]))


def split_line(line: str) -> list[Word]:
    """Words of ``line``; ``segment`` counts commas, so "cafe, bakery" stays two kinds."""
    found: list[Word] = []
    for segment, piece in enumerate(normal(line).replace(";", ",").replace("।", ",").split(",")):
        found += [Word(word, segment) for word in words(piece)]
    return found[:MAX_WORDS]


def run_of(
    line: Sequence[Word], start: int, step: int, among: frozenset[str], limit: int
) -> list[Word]:
    """Up to ``limit`` free words next to ``start``, going by ``step``, while in ``among``."""
    found: list[Word] = []
    i = start + step
    while 0 <= i < len(line) and len(found) < limit and not line[i].used:
        if line[i].read not in among:
            break
        found.append(line[i])
        i += step
    return found
