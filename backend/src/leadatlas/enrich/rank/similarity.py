"""Site context and value-to-site similarity (04-enrich.md sections 5 and 7)."""

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import IntEnum

from leadatlas.domain import ListingHints

SIMILAR_RATIO = 0.75
MIN_CONTAINED = 4
MIN_NAME_TOKEN = 3
MIN_KEY_TOKEN = 5
_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_TOKEN_SPLIT = re.compile(r"[\W_]+")
STOP_WORDS = frozenset(
    [
        "ltd",
        "limited",
        "llc",
        "inc",
        "corp",
        "co",
        "company",
        "gmbh",
        "ag",
        "kg",
        "ug",
        "ohg",
        "sarl",
        "sas",
        "sa",
        "srl",
        "spa",
        "sl",
        "bv",
        "nv",
        "pvt",
        "plc",
        "pty",
        "lda",
        "ltda",
        "the",
        "and",
        "of",
        "for",
        "der",
        "die",
        "das",
        "und",
        "le",
        "la",
        "les",
        "de",
        "du",
        "des",
        "et",
        "el",
        "los",
        "las",
        "il",
        "lo",
        "di",
        "da",
        "do",
        "dos",
    ]
)


class Relation(IntEnum):
    """How a value relates to the site; higher is closer."""

    NONE = 0
    SIMILAR = 1
    EQUAL = 2


def fold(text: str) -> str:
    """NFKD, drop combining marks, casefold."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def norm(text: str) -> str:
    """Fold and keep only ``[a-z0-9]``."""
    return _NON_ALNUM.sub("", fold(text))


def name_tokens(name: str) -> tuple[str, ...]:
    """Tokens of a listing name: folded, 3+ chars, legal forms and function words dropped."""
    tokens = (token for token in _TOKEN_SPLIT.split(fold(name)) if token)
    return tuple(t for t in tokens if len(t) >= MIN_NAME_TOKEN and t not in STOP_WORDS)


def relation(a: str, b: str) -> Relation:
    """Relation of two normalised strings: equal, similar (containment or ratio), or none."""
    if not a or not b:
        return Relation.NONE
    if a == b:
        return Relation.EQUAL
    shorter, longer = sorted((a, b), key=len)
    if len(shorter) >= MIN_CONTAINED and shorter in longer:
        return Relation.SIMILAR
    if SequenceMatcher(None, a, b).ratio() >= SIMILAR_RATIO:
        return Relation.SIMILAR
    return Relation.NONE


@dataclass(frozen=True, slots=True)
class SiteContext:
    """What the ranking knows about the crawled site and its listing."""

    site_domain: str | None
    input_domain: str | None
    hints: ListingHints
    regions: tuple[str, ...] = ()

    @property
    def own_domains(self) -> frozenset[str]:
        """The registrable domains that count as the site's own."""
        return frozenset(d for d in (self.site_domain, self.input_domain) if d)

    def keys(self) -> tuple[str, ...]:
        """Comparison keys: site labels, the joined name tokens, and name tokens of 5+ chars."""
        domains = (self.site_domain, self.input_domain)
        labels = [domain.split(".", 1)[0] for domain in domains if domain]
        tokens = name_tokens(self.hints.name)
        candidates = [*labels, "".join(tokens), *(t for t in tokens if len(t) >= MIN_KEY_TOKEN)]
        return tuple(dict.fromkeys(key for key in map(norm, candidates) if key))


def best_relation(value: str, keys: tuple[str, ...]) -> Relation:
    """Best relation of ``value`` (normalised here) to any of the site's comparison ``keys``."""
    target = norm(value)
    return max((relation(target, key) for key in keys), default=Relation.NONE)
