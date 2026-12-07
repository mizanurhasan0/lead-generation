"""Vendor-credit context ("website by ...") shared by the extractors (04-enrich.md section 6)."""

CREDIT_PHRASES = (
    "designed by",
    "developed by",
    "powered by",
    "website by",
    "site by",
    "web design",
    "webdesign",
    "erstellt von",
    "umsetzung",
    "réalisation",
    "créé par",
    "diseñado por",
    "desarrollado por",
    "realizzato da",
    "sviluppato da",
    "desenvolvido por",
)
TEXT_WINDOW = 80
"""Chars before a text match that are searched for a credit phrase."""


def is_credit(context: str) -> bool:
    """Return whether ``context`` contains a vendor-credit phrase (case-insensitive)."""
    folded = context.casefold()
    return any(phrase in folded for phrase in CREDIT_PHRASES)


def credit_before(text: str, start: int) -> bool:
    """Return whether the ``TEXT_WINDOW`` chars before ``start`` hold a credit phrase."""
    return is_credit(text[max(0, start - TEXT_WINDOW) : start])
