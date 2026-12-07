"""What a person means by one line typed into the lead search.

"nearest sofware firm in gulshan without website", "gulshan e resturant jader website nai" and
"মিরপুর ১০ এ ফার্মেসি" each become a kind of business, areas, contact wishes and an order. The
rules are fixed word lists and spelling correction: no data source, no model, no network, so the
answer is instant, free and the same every time. Words that match no rule are kept as a name
search, so "Star Kabab" still finds the restaurant. Each understood piece is reported back with
the words it came from, so the page can show how the line was read.

Reading order: contact wishes ("no website"), then nearness and order ("nearest", "best"), then
areas ("Mirpur 10"), then filler; what is left is the kind of business, or else a name.
"""

from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Final

from leadatlas.domain.base import DomainModel
from leadatlas.domain.category_search import KIND_WORDS, knows_kind, spell_kind
from leadatlas.domain.dhaka_areas import AREAS, Area
from leadatlas.domain.models.open_data import LeadBoardSort
from leadatlas.domain.typed_text import closest, normal, words

MAX_WORDS: Final = 24
MAX_AREAS: Final = 3


class IntentPart(StrEnum):
    """What one understood piece of the line sets."""

    KIND = "kind"
    NAME = "name"
    AREA = "area"
    WEBSITE = "website"
    PHONE = "phone"
    EMAIL = "email"
    ORDER = "order"


class Understood(DomainModel):
    """One piece of the line as it was read: ``label`` for people, ``typed`` as written."""

    part: IntentPart
    label: str
    typed: str


class SearchIntent(DomainModel):
    """The search a line asks for. ``None`` means the line said nothing about it."""

    category: str | None = None
    text: str | None = None
    areas: tuple[str, ...] = ()
    has_website: bool | None = None
    has_phone: bool | None = None
    has_email: bool | None = None
    near: bool = False
    sort: LeadBoardSort | None = None
    understood: tuple[Understood, ...] = ()
    ignored: tuple[str, ...] = ()


def _set(text: str) -> frozenset[str]:
    return frozenset(normal(word) for word in text.split())


# Word lists, English, Banglish (Bangla in Latin letters) and Bangla.
_SUBJECTS: Final = {
    IntentPart.WEBSITE: _set("website websites site web webpage webside wabsite ওয়েবসাইট সাইট"),
    IntentPart.PHONE: _set("phone phones number numbers num ফোন নম্বর নাম্বার"),
    IntentPart.EMAIL: _set("email emails mail gmail ইমেইল ইমেল মেইল"),
}
_SUBJECT_NAMES: Final = {
    IntentPart.WEBSITE: "website",
    IntentPart.PHONE: "phone",
    IntentPart.EMAIL: "email",
}
_NEGATIVE: Final = _set(
    "no not without none non missing nai nei nay nahi nae chara chhara sara নাই নেই ছাড়া নি"
)
_POSITIVE: Final = _set("with has have having ache ase aache achhe ace soho wala wale আছে সহ ওয়ালা")
_LINKING: Final = _set(
    "jader jar jara jegular jeta emon such that which who whose any own their er r but kintu "
    "যাদের যার যারা এমন কিন্তু এর"
)
_JOINING: Final = _set("and or ও এবং")
_NEAR: Final = _set(
    "near nearest nearby closest close around kache kachhe kase kachakachi kasakasi kacher "
    "nikote pashe pase কাছে কাছাকাছি কাছের নিকটে পাশে"
)
_HERE: Final = _set("me my amar here ekhane location আমার এখানে")
_BEST_RATED: Final = _set("best top rated highest rating ratings sera shera bhalo valo সেরা ভালো")
_MOST_REVIEWED: Final = _set("popular famous reviews reviewed review jonopriyo জনপ্রিয় বিখ্যাত")
_FILLER: Final = _set(
    "in at on of the for from to a an i want need needs looking look show find search get give "
    "list all some please pls plz dhaka city area e te ke theke gulo guli dekhao dao chai lagbe "
    "khujo khuji koro den amake kon kothay ঢাকা এ তে কে থেকে গুলো গুলি দেখাও দাও চাই লাগবে "
    "খুঁজে খোঁজো আমাকে কোথায় কোন"
)
# Endings glued to a word: "গুলশানে" is in Gulshan, "dhanmondite" in Dhanmondi.
_SUFFIXES: Final = tuple(
    normal(s)
    for s in (
        *("গুলোতে", "গুলোর", "গুলো", "তে", "ের", "এর", "য়", "ে", "র", "এ"),
        *("te", "er", "ey", "ay", "e", "r", "y"),
    )
)
_CUES: Final = (
    frozenset().union(*_SUBJECTS.values())
    | _NEGATIVE
    | _POSITIVE
    | _LINKING
    | _JOINING
    | _NEAR
    | _HERE
    | _BEST_RATED
    | _MOST_REVIEWED
    | _FILLER
)
_ALIASES: Final = {alias: area for area in AREAS for alias in area.aliases}
_LONGEST_ALIAS: Final = max(map(len, _ALIASES))
_AREA_WORDS: Final = frozenset(word for alias in _ALIASES for word in alias)
_MIN_FUZZY: Final = 5  # the shortest area word a misspelling is corrected towards
_AREA_TARGETS: Final = frozenset(w for w in _AREA_WORDS if len(w) >= _MIN_FUZZY and w.isascii())
_KIND_TARGETS: Final = frozenset(w for w in KIND_WORDS if w.isascii())


_QUALIFYING: Final = _NEGATIVE | _POSITIVE | _LINKING
_SUBJECT_PREFIX: Final = _set("mobile contact cell e web")  # "mobile number", "web site"
_STEM_TARGETS: Final = _AREA_WORDS | KIND_WORDS


class _Word:
    """One word of the line: as typed, as read, and whether a rule has used it."""

    __slots__ = ("read", "segment", "typed", "used")

    def __init__(self, typed: str, segment: int) -> None:
        self.typed = typed
        self.read = typed
        self.segment = segment
        self.used = False


class _Reading:
    """The line being read and what has been found in it so far."""

    def __init__(self, line: str) -> None:
        self.words = _split(line)
        self.fields: dict[str, object] = {}
        self.understood: list[Understood] = []
        self.ignored: list[str] = []

    def free(self, among: frozenset[str]) -> list[_Word]:
        return [w for w in self.words if not w.used and w.read in among]

    def take(self, taken: Iterable[_Word]) -> str:
        """Mark ``taken`` used; the words as typed, in line order."""
        chosen = sorted(set(taken), key=self.words.index)
        for word in chosen:
            word.used = True
        return " ".join(w.typed for w in chosen)

    def found(self, part: IntentPart, label: str, typed: str) -> None:
        self.understood.append(Understood(part=part, label=label, typed=typed))

    def intent(self) -> SearchIntent:
        order = {part: i for i, part in enumerate(IntentPart)}
        understood = sorted(self.understood, key=lambda u: order[u.part])
        return SearchIntent.model_validate(
            {**self.fields, "understood": tuple(understood), "ignored": tuple(self.ignored)}
        )


def _split(line: str) -> list[_Word]:
    """Words of ``line``; ``segment`` counts commas, so "cafe, bakery" stays two kinds."""
    found: list[_Word] = []
    for segment, piece in enumerate(normal(line).replace(";", ",").replace("।", ",").split(",")):
        found += [_Word(word, segment) for word in words(piece)]
    return found[:MAX_WORDS]


def _stem(word: str, known: frozenset[str]) -> str | None:
    """``word`` without a glued ending, when that leaves a known word: "গুলশানে" is "গুলশান"."""
    if word in known:
        return None
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and (stem := word.removesuffix(suffix)) in known:
            return stem
    return None


def _subject(word: str) -> IntentPart | None:
    for part, names in _SUBJECTS.items():
        if word in names:
            return part
    return None


def _run(
    line: Sequence[_Word], start: int, step: int, among: frozenset[str], limit: int
) -> list[_Word]:
    """Up to ``limit`` words next to ``start``, going by ``step``, while they are in ``among``."""
    found: list[_Word] = []
    i = start + step
    while 0 <= i < len(line) and len(found) < limit and line[i].read in among:
        found.append(line[i])
        i += step
    return found


def _read_contacts(reading: _Reading) -> None:
    """``no website``, ``website nai``, ``with phone``, ``email ache``; "and" shares a wish.

    A subject word on its own ("website") is not a wish: it may be a kind ("web design").
    """
    line = reading.words
    wishes: dict[IntentPart, tuple[bool, list[_Word]]] = {}
    carried: bool | None = None
    for i, word in enumerate(line):
        part = _subject(word.read)
        if part is None:
            if word.read not in _JOINING and word.read not in _SUBJECT_PREFIX:
                carried = None
            continue
        same = _SUBJECTS[part] | _SUBJECT_PREFIX
        before = _run(line, i, -1, same, 1)
        after = _run(line, i, 1, _SUBJECTS[part], 1)
        edge_left = i - len(before)
        edge_right = i + len(after)
        around = _run(line, edge_left, -1, _QUALIFYING, 3) + _run(
            line, edge_right, 1, _QUALIFYING, 2
        )
        values = {w.read in _POSITIVE for w in around if w.read in _NEGATIVE | _POSITIVE}
        wish = False if False in values else (True if values else carried)
        if wish is None:
            continue
        if not values and edge_left > 0 and line[edge_left - 1].read in _JOINING:
            around.append(line[edge_left - 1])
        wishes.setdefault(part, (wish, [*before, word, *after, *around]))
        carried = wish
    for part, (wish, used) in wishes.items():
        typed = reading.take(used)
        name = part.value
        if part is IntentPart.WEBSITE:
            reading.fields["has_website"] = wish
        elif wish:
            reading.fields[f"has_{name}"] = True
        else:
            reading.ignored.append(typed)  # the board lists only leads that can be reached
            continue
        reading.found(part, f"Has {name}" if wish else f"No {name}", typed)


def _read_order(reading: _Reading) -> None:
    """ "nearest", "কাছে": by distance; "best": by rating; "popular": by reviews."""
    near = reading.free(_NEAR)
    if near:  # nearness wins; "popular" or "best" next to it is not a kind
        typed = reading.take(near + reading.free(_HERE | _BEST_RATED | _MOST_REVIEWED))
        reading.fields |= {"near": True, "sort": LeadBoardSort.DISTANCE}
        reading.found(IntentPart.ORDER, "Nearest first", typed)
        return
    for cues, sort, label in (
        (_BEST_RATED, LeadBoardSort.RATING, "Highest rating first"),
        (_MOST_REVIEWED, LeadBoardSort.REVIEWS, "Most reviews first"),
    ):
        if cue := reading.free(cues):
            reading.fields["sort"] = sort
            reading.found(IntentPart.ORDER, label, reading.take(cue))
            return


def _area_word(word: str) -> str:
    """How ``word`` reads as part of an area name; unchanged when it reads as something else."""
    if word in _AREA_WORDS or word in KIND_WORDS or word in _CUES or word.isdigit():
        return word
    if (stem := _stem(word, _STEM_TARGETS)) is not None:
        return stem
    if closest(word, _KIND_TARGETS) is not None:
        return word  # a misspelt kind ("resturant") is left for the kind reader
    return closest(word, _AREA_TARGETS) or word


def _read_areas(reading: _Reading) -> None:
    """The areas named, longest name first: "mirpur 10" before "mirpur"; at most three."""
    line = reading.words
    read = [_area_word(w.read) if not w.used else "" for w in line]
    found: list[tuple[Area, list[_Word]]] = []
    for size in range(min(_LONGEST_ALIAS, len(line)), 0, -1):
        for start in range(len(line) - size + 1):
            span = line[start : start + size]
            area = _ALIASES.get(tuple(read[start : start + size]))
            if area is None or any(w.used for w in span):
                continue
            for w in span:
                w.used = True
            if all(area.key != other.key for other, _ in found):
                found.append((area, span))
    found = sorted(found, key=lambda item: line.index(item[1][0]))[:MAX_AREAS]
    reading.fields["areas"] = tuple(area.key for area, _ in found)
    for area, span in found:
        reading.found(IntentPart.AREA, area.name, " ".join(w.typed for w in span))


def _read_kind(reading: _Reading) -> None:
    """What is left: a kind of business when it names one ("sofware firm"), else a name."""
    for word in reading.free(_FILLER | _LINKING | _HERE):
        word.used = True
    pieces: dict[int, list[str]] = {}
    for word in reading.words:
        if not word.used:
            pieces.setdefault(word.segment, []).append(_stem(word.read, KIND_WORDS) or word.read)
    for piece in pieces.values():  # "restaurant and" once "gulshan" was taken out
        while piece and piece[-1] in _JOINING:
            piece.pop()
        while piece and piece[0] in _JOINING:
            piece.pop(0)
    left = ", ".join(" ".join(p) for p in pieces.values() if p)
    if not left:
        return
    if knows_kind(left):
        reading.fields["category"] = left
        reading.found(IntentPart.KIND, spell_kind(left), left)
    else:
        reading.fields["text"] = left
        reading.found(IntentPart.NAME, f"“{left}”", left)


def understand_search(line: str) -> SearchIntent:
    """Read ``line``. An empty or unreadable line asks for nothing."""
    reading = _Reading(line)
    for reader in (_read_contacts, _read_order, _read_areas, _read_kind):
        reader(reading)
    return reading.intent()
