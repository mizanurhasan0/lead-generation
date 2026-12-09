"""Readers for the limits a search line may set.

"4 star er upore", "at least 100 reviews", "mobile number ache", "facebook page ache" and
"kfc chara" each set one limit. A number counts only next to its word ("4 star"), so "Mirpur 10"
stays an area. "mobile" counts only before "number", so "mobile shop" stays a kind of business.
"""

from collections.abc import Callable
from typing import Final

from leadatlas.domain.search_reading import (
    JOINING,
    NEGATIVE,
    POSITIVE,
    QUALIFYING,
    IntentPart,
    Reading,
    Word,
    run_of,
    word_set,
)

MAX_EXCLUDED: Final = 5
MAX_RATING: Final = 5.0
MAX_REVIEWS: Final = 1_000_000

STARS: Final = word_set("star stars rating ratings rated tara tarka তারকা স্টার রেটিং")
REVIEWS: Final = word_set("review reviews reviewed রিভিউ")
MORE: Final = word_set(
    "with having has above over plus more least minimum min atleast or er at theke upore upor "
    "opore beshi besi উপরে বেশি অথবা কমপক্ষে ন্যূনতম থেকে"
)
MOBILE: Final = word_set("mobile cell personal মোবাইল")
NUMBER: Final = word_set("number numbers num nambar nombor নম্বর নাম্বার")
SOCIAL: Final = word_set("facebook fb facebok fecebook social instagram insta ফেসবুক ইনস্টাগ্রাম সোশ্যাল")
PAGE: Final = word_set("page pages pej account id পেজ পেইজ একাউন্ট")
LEAVE_OUT_BEFORE: Final = word_set("except excluding exclude without minus skip not")
LEAVE_OUT_AFTER: Final = word_set("chara chhara sara bade baad baade বাদে ছাড়া বাদ")
CUES: Final = (
    STARS | REVIEWS | MORE | MOBILE | NUMBER | SOCIAL | PAGE | LEAVE_OUT_BEFORE | LEAVE_OUT_AFTER
)


def _number(word: Word, low: float, high: float) -> float | None:
    if word.used:
        return None
    try:
        value = float(word.read)
    except ValueError:
        return None
    return value if low <= value <= high else None


def _limit(
    reading: Reading, cues: frozenset[str], low: float, high: float
) -> tuple[float, str] | None:
    """The first number next to one of ``cues`` ("4 star", "rating 4"), with its words."""
    line = reading.words
    for i, word in enumerate(line):
        if word.used or word.read not in cues:
            continue
        for at in (i - 1, i + 1):
            if not 0 <= at < len(line) or (value := _number(line[at], low, high)) is None:
                continue
            first, last = min(at, i), max(at, i)
            used = [*run_of(line, first, -1, MORE, 3), *line[first : last + 1]]
            used += run_of(line, last, 1, MORE, 3)
            return value, reading.take(used)
    return None


def read_rating(reading: Reading) -> None:
    """ "4 star", "4.5+ rating", "rating 4 er upore", and the same in Bangla: a minimum rating."""
    found = _limit(reading, STARS, 1.0, MAX_RATING)
    if found:
        value, typed = found
        reading.fields["min_rating"] = value
        reading.found(IntentPart.RATING, f"Rating {value:g}+", typed)


def read_reviews(reading: Reading) -> None:
    """ "100+ reviews", "at least 50 reviews", "50 review er beshi": a minimum review count."""
    found = _limit(reading, REVIEWS, 1, MAX_REVIEWS)
    if found:
        value, typed = found
        reading.fields["min_reviews"] = int(value)
        reading.found(IntentPart.REVIEWS, f"{int(value):,}+ reviews", typed)


def _qualified(reading: Reading, words: list[Word]) -> tuple[bool | None, list[Word]]:
    """The wish around ``words`` ("ache", "nai") and the qualifying words it came from."""
    line = reading.words
    first, last = line.index(words[0]), line.index(words[-1])
    around = run_of(line, first, -1, QUALIFYING, 3) + run_of(line, last, 1, QUALIFYING, 2)
    values = {w.read in POSITIVE for w in around if w.read in NEGATIVE | POSITIVE}
    wish = False if False in values else (True if values else None)
    return wish, around


def _wish(
    reading: Reading,
    subjects: frozenset[str],
    follows: frozenset[str],
    bare: Callable[[list[Word]], bool],
) -> tuple[bool, str] | None:
    """A subject word, the word after it when in ``follows``, and the wish around them."""
    line = reading.words
    for i, word in enumerate(line):
        if word.used or word.read not in subjects:
            continue
        words = [word, *run_of(line, i, 1, follows, 1)]
        wish, around = _qualified(reading, words)
        if wish is None and not bare(words):
            continue
        return wish is not False, reading.take(words + around)
    return None


def read_mobile(reading: Reading) -> None:
    """ "mobile number", "মোবাইল নম্বর আছে": only leads whose phone is a mobile."""
    found = _wish(reading, MOBILE, NUMBER, lambda words: len(words) > 1)
    if found is None:
        return
    wanted, typed = found
    if not wanted:
        reading.ignored.append(typed)  # the board lists only leads that can be reached
        return
    reading.fields |= {"mobile_only": True, "has_phone": True}
    reading.found(IntentPart.MOBILE, "Mobile number", typed)


def read_social(reading: Reading) -> None:
    """ "facebook page", "fb ache", "with instagram": only leads with a social page.

    A bare "facebook" may be part of a name or a kind ("facebook marketing"), so it needs a
    wish or "page" next to it.
    """
    found = _wish(reading, SOCIAL, PAGE, lambda words: len(words) > 1)
    if found is None:
        return
    wanted, typed = found
    if not wanted:
        reading.ignored.append(typed)
        return
    reading.fields["has_social"] = True
    reading.found(IntentPart.SOCIAL, "Has social page", typed)


def _names(line: list[Word], start: int, step: int, known: frozenset[str]) -> list[list[Word]]:
    """Names next to a leave-out word, nearest first: "kfc and pizza hut" is two names.

    A joining word between two names is kept with the first, so it is used up too.
    """
    names: list[list[Word]] = [[]]
    i = start + step
    while 0 <= i < len(line) and not line[i].used and len(names) <= MAX_EXCLUDED:
        word = line[i]
        if word.read in JOINING and names[-1]:
            names.append([word])
        elif word.read in known or word.read.isdigit():
            break
        else:
            names[-1].append(word)
        i += step
    return [name for name in names if any(w.read not in JOINING for w in name)]


def _typed(name: list[Word], line: list[Word]) -> str:
    return " ".join(w.typed for w in sorted(name, key=line.index) if w.read not in JOINING)


def read_leave_out(reading: Reading, known: frozenset[str]) -> None:
    """ "except kfc", "without pizza hut", "kfc chara", "কেএফসি বাদে": names to leave out.

    ``known``: words other readers give a meaning to; they end a name.
    """
    line = reading.words
    left_out: list[str] = []
    for i, word in enumerate(line):
        if word.used or word.read not in LEAVE_OUT_BEFORE | LEAVE_OUT_AFTER:
            continue
        step = 1 if word.read in LEAVE_OUT_BEFORE else -1
        names = _names(line, i, step, known | CUES)
        if not names:  # "restaurant not in gulshan": a cue alone would become part of the kind
            reading.ignored.append(reading.take([word]))
            continue
        typed = reading.take([word, *(w for name in names for w in name)])
        found = [_typed(name, line) for name in names]
        if step < 0:
            found.reverse()
        left_out += found
        reading.found(IntentPart.EXCLUDE, "Not " + ", ".join(f"“{n}”" for n in found), typed)
    if left_out:
        reading.fields["exclude"] = tuple(dict.fromkeys(left_out))[:MAX_EXCLUDED]
