"""What kind of business a person means by what they typed.

"restaurants", "resturant" and "রেস্টুরেন্ট" all mean restaurants, and a "software firm" is listed
by the sources as software development, an information technology company or an IT service.
Pure text rules: no data source, no model. A word nobody listed here still works: as the start
of a word, or as a whole word when it is short ("bar" is not "barber").
"""

import re
import unicodedata
from collections.abc import Mapping
from difflib import get_close_matches
from typing import Final, NamedTuple


class CategoryGroup(NamedTuple):
    """One alternative; every part that is not empty must match.

    ``any_of``: one of these phrases. ``starts``: each begins a word. ``words``: each is a word.
    """

    any_of: tuple[str, ...] = ()
    starts: tuple[str, ...] = ()
    words: tuple[str, ...] = ()


# (what people type, what the sources call it), comma separated.
_CONCEPTS: Final[tuple[tuple[str, str], ...]] = (
    ("restaurant, eatery, dining, রেস্টুরেন্ট, রেস্তোরাঁ, রেস্তোরা, খাবার হোটেল",
     "restaurant, diner, food court, bistro"),
    ("food, খাবার", "food, restaurant, cafe, bakery"),
    ("cafe, café, coffee, coffee shop, tea, ক্যাফে, কফি", "cafe, coffee shop, tea house, tea room"),
    ("bakery, cake, sweet, sweet shop, মিষ্টি, বেকারি", "bakery, sweet shop, dessert, candy store"),
    ("software, softwear, software development, software developer, it, tech, technology, "
     "app development, app developer, সফটওয়্যার, আইটি",
     "software development, software company, information technology, it service, web designer, "
     "web hosting, website designer, computer software"),
    ("web design, web designer, web development, web developer, website",
     "web designer, website designer, web hosting"),
    ("marketing, digital marketing, advertising, ad, ads, seo, মার্কেটিং",
     "marketing, advertising, internet marketing"),
    ("computer, laptop, কম্পিউটার", "computer"),
    ("mobile, mobile phone, phone, মোবাইল", "mobile phone, cell phone, telephone"),
    ("clothing, cloth, clothes, fashion, boutique, dress, কাপড়, পোশাক",
     "clothing, fashion, boutique, clothes"),
    ("garment, textile, গার্মেন্টস", "garment, textile, apparel manufacturer, clothing manufacturer"),
    ("pharmacy, medicine, drug store, ফার্মেসি, ঔষধ, ওষুধ", "pharmacy, drug store"),
    ("hospital, হাসপাতাল", "hospital"),
    ("clinic, ক্লিনিক", "clinic, medical center"),
    ("doctor, physician, ডাক্তার", "doctor, physician, medical center, family practice"),
    ("dentist, dental, ডেন্টাল", "dental, dentist"),
    ("diagnostic, lab, pathology, ডায়াগনস্টিক", "diagnostic, laboratory, medical lab"),
    ("school, স্কুল", "school, kindergarten"),
    ("college, university, কলেজ, বিশ্ববিদ্যালয়", "college, university"),
    ("coaching, tuition, tutor, training, কোচিং",
     "coaching, tutoring, tutor, training center, educational service"),
    ("salon, saloon, parlor, parlour, beauty, beauty salon, beauty parlor, beauty parlour, "
     "পার্লার, সেলুন",
     "beauty salon, hair salon, barber, spa, nail salon"),
    ("gym, fitness, জিম", "gym, fitness, yoga"),
    ("hotel, hostel, resort, guest house, হোটেল", "hotel, resort, guest house, lodging, hostel"),
    ("real estate, real estate developer, property, property developer, রিয়েল এস্টেট",
     "real estate, home developer, property developer, builder, property management"),
    ("interior, interior design, ইন্টেরিয়র", "interior design"),
    ("furniture, ফার্নিচার", "furniture"),
    ("electronics, ইলেকট্রনিক্স", "electronics"),
    ("grocery, supermarket, super shop, মুদি", "grocery, supermarket, convenience store"),
    ("travel, tour, ticket, ট্রাভেল", "travel service, travel agency, tour, travel agent"),
    ("event, wedding, ইভেন্ট", "event, wedding"),
    ("lawyer, law, law firm, legal, advocate, উকিল", "lawyer, legal, law firm, attorney"),
    ("accounting, accountant, tax, audit", "accounting, accountant, tax, audit, bookkeeping"),
    ("car wash", "car wash"),
    ("car, auto, garage, গাড়ি", "car dealer, automotive, auto, car rental, car repair"),
    ("bank, ব্যাংক", "bank"),
    ("printing, print, press", "printing, printer"),
    ("photography, photo, photographer", "photography, photographer, photo studio"),
    ("consultant, consultancy", "consultant, consulting"),
    ("jewelry, jewellery, gold, জুয়েলারি", "jewelry, jewellery, jeweler"),
    ("shoe, footwear, জুতা", "shoe, footwear"),
    ("ngo, charity", "social or community service, charity, non profit"),
    ("mosque, মসজিদ", "mosque, muslim place of worship"),
)  # fmt: skip

_FILLER_WORDS: Final = (
    "a an the and in of near firm company business shop store service agency office center "
    "centre house দোকান কোম্পানি প্রতিষ্ঠান"
)
_FILLER: Final = frozenset(_FILLER_WORDS.split())
_ALTERNATIVES: Final = re.compile(r"[,|;।]+|\bor\b")
_JOINED: Final = re.compile(r"\band\b|&| ও | এবং ")
_IE_PLURALS: Final = {"movies": "movie", "cookies": "cookie", "buses": "bus"}
# Fuzzy correction only towards long words with no real-word neighbour: "welding" is not "wedding".
_TYPO_TARGETS: Final = (
    "restaurant", "pharmacy", "hospital", "software", "furniture", "electronics", "photography",
    "consultant", "diagnostic", "jewellery", "university", "supermarket",
)  # fmt: skip
_BETWEEN_WORDS: Final = re.compile(r"[\s!\"$%&'()*./:<=>?@\[\\\]^_`{}~\-]+")
_SHORT_WORD: Final = 3
_TYPO_CUTOFF: Final = 0.84
_MAX_ALTERNATIVES: Final = 8


def _singular(word: str) -> str:
    if word in _IE_PLURALS:
        return _IE_PLURALS[word]
    if len(word) <= _SHORT_WORD or not word.isascii() or word.endswith(("ss", "us", "is")):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    return word.removesuffix("s")


def _normal(text: str) -> str:
    """One spelling per letter: keyboards type Bangla ড় and য় in two different ways."""
    return unicodedata.normalize("NFC", text.casefold())


def _words(phrase: str) -> tuple[str, ...]:
    return tuple(_singular(w) for w in _BETWEEN_WORDS.split(_normal(phrase)) if w)


def _listed(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(",") if part.strip())


_ALIASES: Final[Mapping[tuple[str, ...], tuple[str, ...]]] = {
    _words(alias): _listed(terms) for aliases, terms in _CONCEPTS for alias in _listed(aliases)
}
_LONGEST: Final = max(map(len, _ALIASES))
_VOCABULARY: Final = tuple(sorted({word for alias in _ALIASES for word in alias}))


def _corrected(word: str) -> str:
    if word in _VOCABULARY or word in _FILLER:
        return word
    close = get_close_matches(word, _TYPO_TARGETS, n=1, cutoff=_TYPO_CUTOFF)
    return close[0] if close else word


def _concept(words: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The terms of the longest alias in ``words`` (the last one, "food court"), and the rest."""
    for size in range(min(_LONGEST, len(words)), 0, -1):
        for start in range(len(words) - size, -1, -1):
            terms = _ALIASES.get(words[start : start + size])
            if terms is not None:
                return terms, words[:start] + words[start + size :]
    return (), words


def _group(phrase: str) -> CategoryGroup | None:
    words = tuple(_corrected(w) for w in _words(phrase))
    terms, rest = _concept(words)
    extra = tuple(w for w in rest if w not in _FILLER and len(w) > 1)
    if not terms and not extra:
        extra = words  # only "shop" or "service": that is then what was asked for
    if not terms and not extra:
        return None
    long = tuple(w for w in extra if len(w) > _SHORT_WORD)
    return CategoryGroup(terms, long, tuple(w for w in extra if len(w) <= _SHORT_WORD))


def _kinds(part: str) -> list[str]:
    """ "hotel and restaurant" is two kinds; "bar and grill restaurant" is one."""
    pieces = _JOINED.split(part)
    known = all(_concept(tuple(map(_corrected, _words(p))))[0] for p in pieces)
    return pieces if known else [part]


def understand_category(phrase: str) -> tuple[CategoryGroup, ...]:
    """Alternatives for ``phrase``, any of which may match. Empty when it holds no word."""
    parts = [piece for part in _ALTERNATIVES.split(_normal(phrase)) for piece in _kinds(part)][
        :_MAX_ALTERNATIVES
    ]
    return tuple(group for part in parts if (group := _group(part)) is not None)


KIND_WORDS: Final = frozenset(_VOCABULARY) | _FILLER | frozenset(_TYPO_TARGETS)
"""Every word this module gives a meaning to, so another reader does not take it for its own."""


def knows_kind(phrase: str) -> bool:
    """Whether ``phrase`` names a listed kind of business, misspelt or not."""
    return any(group.any_of for group in understand_category(phrase))


def spell_kind(phrase: str) -> str:
    """``phrase`` as understood, misspellings corrected: "sofware firm" is "software firm"."""
    return " ".join(_corrected(word) for word in _words(phrase))


KIND_PHRASES: Final = tuple(sorted({" ".join(alias) for alias in _ALIASES}))
"""Every kind of business as people type it, for suggestions while typing."""
