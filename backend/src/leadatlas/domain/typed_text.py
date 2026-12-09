"""One spelling for what people type, so that equal words compare equal.

Case, Unicode form, Bangla digits and invisible joiners are made uniform, and text is cut into
words at spaces and punctuation. Words are not cut with ``\\w``: Python does not count Bangla
vowel signs (``ি``, ``া``) as word characters, which would split "গুলশান" into pieces.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Final

_BANGLA_DIGITS: Final = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
# Zero-width space, non-joiner, joiner and BOM: keyboards insert them differently.
_INVISIBLE: Final = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"))
_BETWEEN_WORDS: Final = re.compile(r"[\s!\"#$%&'()*+,./:;<=>?@\[\\\]^_`{|}~\-\u0964\u2014\u2013]+")
_LETTER_DIGIT: Final = re.compile(r"(?<=[^\d\s.])(?=\d)|(?<=\d)(?=[^\d\s.])")
_DECIMAL_POINT: Final = re.compile(r"(?<=\d)\.(?=\d)")
_KEPT_POINT: Final = "\u2024"  # one dot leader stands in for a decimal point while splitting
_MIN_LENGTH: Final = 4
_SHORT: Final = 7
_SHORT_CUTOFF: Final = 0.8
_LONG_CUTOFF: Final = 0.75


def normal(text: str) -> str:
    """Lower case (Unicode case folding), NFC, ASCII digits, no invisible characters."""
    folded = unicodedata.normalize("NFC", text.casefold())
    return folded.translate(_BANGLA_DIGITS).translate(_INVISIBLE)


def words(text: str) -> tuple[str, ...]:
    """The words of ``text`` after ``normal``; "Mirpur-10" and "mirpur10" are both two words.

    A decimal point stays inside its number: "4.5 star" is two words, not three.
    """
    spaced = _DECIMAL_POINT.sub(_KEPT_POINT, _LETTER_DIGIT.sub(" ", normal(text)))
    return tuple(w.replace(_KEPT_POINT, ".") for w in _BETWEEN_WORDS.split(spaced) if w)


def closest(word: str, candidates: frozenset[str]) -> str | None:
    """The candidate ``word`` is most likely a misspelling of, or ``None``.

    Only words of four letters or more are corrected, and only Latin ones: a short word has too
    many near neighbours, and a Bangla spelling mistake is rarely one letter. Longer words
    tolerate a little more difference ("motijil" is "motijheel").
    """
    if word in candidates:
        return word
    if len(word) < _MIN_LENGTH or not word.isascii():
        return None
    cutoff = _SHORT_CUTOFF if len(word) < _SHORT else _LONG_CUTOFF
    best, score = None, 0.0
    for candidate in sorted(candidates):  # sorted: a tie always goes the same way
        if abs(len(candidate) - len(word)) > len(word) // 2 or not candidate.isascii():
            continue
        ratio = SequenceMatcher(None, word, candidate).ratio()
        if ratio >= cutoff and ratio > score:
            best, score = candidate, ratio
    return best
