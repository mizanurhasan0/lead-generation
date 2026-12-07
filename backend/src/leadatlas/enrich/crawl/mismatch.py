"""Wrong-website guard (04-enrich.md section 5): does the homepage belong to the listing?"""

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum

from leadatlas.domain import ListingHints, PhoneNormalizer
from leadatlas.enrich.fetch.htmlinfo import PageInfo
from leadatlas.enrich.fetch.urls import site_label

MIN_NSN_DIGITS = 7
MIN_GUARD_CHARS = 200
SCRIPT_SHARE = 0.10
SCRIPT_MIN_CHARS = 200
NAME_MIN = 3
CATEGORY_MIN = 4
CATEGORY_PREFIX = 5
SITE_LABEL_SUBSTRING_MIN = 4
ACRONYM_MIN = 3
UNSPACED_MIN = 2
MISMATCH_ERROR = "mismatch: listing phone, name and category not found on homepage"
STOP_WORDS = frozenset({
    "ltd", "limited", "llc", "inc", "corp", "co", "company", "gmbh", "ag", "kg", "ug", "ohg",
    "sarl", "sas", "sa", "srl", "spa", "sl", "bv", "nv", "pvt", "plc", "pty", "lda", "ltda",
    "the", "and", "of", "for", "der", "die", "das", "und", "le", "la", "les", "de", "du",
    "des", "et", "el", "los", "las", "il", "lo", "di", "da", "do", "dos",
})  # fmt: skip
UNSPACED_SCRIPTS = frozenset({"CJK", "HIRAGANA", "KATAKANA", "THAI", "LAO", "KHMER", "MYANMAR"})
_DIGIT_NOISE = re.compile("[\\s\u00a0().\\-/+]")
_SPLIT = re.compile(r"[^\w]+")


class Signal(Enum):
    """One comparison of the guard."""

    MATCH = "match"
    FAIL = "fail"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GuardVerdict:
    """The three signals and whether the guard fired."""

    fired: bool
    phone: Signal
    name: Signal
    category: Signal


def fold(text: str) -> str:
    """Casefold and strip diacritics (NFKD, combining marks removed)."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def to_ascii_digits(text: str) -> str:
    """Map every Unicode decimal digit to ASCII."""
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)


def script_of(char: str) -> str:
    """Return the first word of the character's Unicode name (``LATIN``, ``BENGALI``, ...)."""
    return unicodedata.name(char, "UNKNOWN").split(" ", 1)[0]


def _tokens(text: str, min_len: int) -> list[str]:
    words = [w for w in _SPLIT.split(fold(text)) if w and w != "_"]
    return [w for w in words if w not in STOP_WORDS and (len(w) >= min_len or _unspaced(w))]


def _unspaced(token: str) -> bool:
    letters = [c for c in token if c.isalpha()]
    return (
        bool(letters) and script_of(letters[0]) in UNSPACED_SCRIPTS and len(token) >= UNSPACED_MIN
    )


def _script_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for char in text:
        if char.isalpha():
            script = script_of(char)
            counts[script] = counts.get(script, 0) + 1
    return counts


def _compatible(token: str, counts: dict[str, int]) -> bool:
    letters = [c for c in token if c.isalpha()]
    if not letters:
        return True  # digits only: script-neutral
    count = counts.get(script_of(letters[0]), 0)
    return count >= SCRIPT_MIN_CHARS or count >= SCRIPT_SHARE * sum(counts.values())


def guard_text(page: PageInfo) -> str:
    """Return the folded text the name and category signals search."""
    parts = [
        page.text,
        page.title or "",
        page.meta.get("description", ""),
        page.meta.get("og:site_name", ""),
    ]
    return fold(" ".join(parts + page.jsonld_names))


def _phone(page: PageInfo, text: str, hints: ListingHints, phones: PhoneNormalizer) -> Signal:
    if hints.phone_e164 is None:
        return Signal.UNKNOWN
    nsn = national_significant_number(hints.phone_e164, phones)
    if nsn is None:
        return Signal.UNKNOWN
    stream = _DIGIT_NOISE.sub(
        "", to_ascii_digits(" ".join([text, *page.tel_hrefs, *page.jsonld_phones]))
    )
    return Signal.MATCH if nsn in stream else Signal.FAIL


def national_significant_number(e164: str, phones: PhoneNormalizer) -> str | None:
    """Return the national significant number of ``e164`` (at least 7 digits), else ``None``.

    The national format's digits without trunk zeros are a suffix of the E.164 digits.
    """
    number = phones.normalize(e164, None)
    if number is None:
        return None
    digits = "".join(c for c in to_ascii_digits(number.national) if c.isdigit()).lstrip("0")
    if len(digits) < MIN_NSN_DIGITS or not e164.endswith(digits):
        return None
    return digits


def _word_match(token: str, text: str, words: set[str]) -> bool:
    return token in text if _unspaced(token) else token in words


def _name(
    text: str, words: set[str], counts: dict[str, int], hints: ListingHints, label: str
) -> Signal:
    tokens = _tokens(hints.name, NAME_MIN)
    usable = [t for t in tokens if _compatible(t, counts)]
    if not tokens or len(usable) < len(tokens) or len(text) < MIN_GUARD_CHARS:
        return Signal.UNKNOWN
    if any(_word_match(t, text, words) for t in usable):
        return Signal.MATCH
    if any(len(t) >= SITE_LABEL_SUBSTRING_MIN and t in label for t in usable):
        return Signal.MATCH
    initials = "".join(w[0] for w in _SPLIT.split(fold(hints.name)) if w)
    if len(initials) >= ACRONYM_MIN and initials == label:
        return Signal.MATCH
    return Signal.FAIL


def _category(text: str, words: set[str], counts: dict[str, int], hints: ListingHints) -> Signal:
    tokens = _tokens(hints.category or "", CATEGORY_MIN)
    if not tokens or len(text) < MIN_GUARD_CHARS or not all(_compatible(t, counts) for t in tokens):
        return Signal.UNKNOWN
    for token in tokens:
        prefix = token[:CATEGORY_PREFIX]
        if _unspaced(token) and token in text:
            return Signal.MATCH
        if any(word.startswith(prefix) for word in words):
            return Signal.MATCH
    return Signal.FAIL


def listing_matches(
    page: PageInfo, site_domain: str, hints: ListingHints, phones: PhoneNormalizer
) -> GuardVerdict:
    """Compare the homepage with the listing; fire only on a failed name plus one more failure."""
    text = guard_text(page)
    words = {w for w in _SPLIT.split(text) if w}
    counts = _script_counts(text)
    phone = _phone(page, text, hints, phones)
    name = _name(text, words, counts, hints, fold(site_label(site_domain)))
    category = _category(text, words, counts, hints)
    fails = sum(s is Signal.FAIL for s in (phone, name, category))
    fired = (
        name is Signal.FAIL
        and phone is not Signal.MATCH
        and category is not Signal.MATCH
        and fails >= 2  # noqa: PLR2004 - "number of FAIL signals >= 2"
    )
    return GuardVerdict(fired, phone, name, category)
