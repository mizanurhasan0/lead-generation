"""Text preparation for phone matching: digit mapping and pre-filters (04-enrich.md 6.2).

Every filter replaces its span by spaces of equal length, so offsets stay valid for the
label and credit windows. All patterns use bounded, non-nested quantifiers.
"""

import re
import unicodedata

MAX_PHONE_TEXT = 1_500_000
LABEL_LOOKAHEAD = 30
PHONE_LABEL_WINDOW = 40

_DATE_PATTERNS = (
    re.compile(r"(?<![\d+./-])\d{1,2}[./-]\d{1,2}[./-]\d{2,4}(?![./-]?\d)"),
    re.compile(r"(?<![\d+./-])\d{4}-\d{2}-\d{2}(?![./-]?\d)"),
    re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)"),
    re.compile(r"(?<!\d)(?:19|20)\d{2} ?[-\u2013] ?(?:19|20)\d{2}(?!\d)"),
    re.compile(r"(?<![\d.])\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(?![\d.])"),
    re.compile(r"(?:[€$£৳]|\b(?:Tk|BDT|USD|EUR|GBP)\b\.?) ?\d[\d.,]{0,20}"),
    re.compile(r"\d[\d.,]{0,20} ?(?:[€$£৳]|\b(?:Tk|BDT|USD|EUR|GBP)\b)"),
)
_DECIMAL = re.compile(r"(?<![\d.])-?\d{1,3}[.,]\d{4,12}(?![\d.])")
"""Coordinates and long decimals; not applied after a ``+<cc>`` prefix or a phone label."""
_COUNTRY_PREFIX = re.compile(r"\+\d{1,3} ?$")
_REGISTRY_LABELS = (
    "VAT No", "VAT ID", "VAT", "USt-IdNr", "UStID", "Steuernummer", "St.-Nr", "HRB", "HRA",
    "Handelsregister", "TVA", "SIRET", "SIREN", "RCS", "NIF", "CIF", "P.IVA", "Partita IVA",
    "Codice Fiscale", "CNPJ", "CPF", "NIPC", "KvK", "BTW", "CVR", "ABN", "ACN", "EIN", "TIN",
    "BIN", "GSTIN", "DUNS", "IBAN", "BIC", "SWIFT", "Account No", "A/C", "Konto",
    "Trade License", "License No", "Reg No", "Registration No", "Company No", "Order No",
    "Invoice", "ISBN", "PO Box", "P.O. Box", "Postfach", "PLZ", "ZIP", "Fax", "Telefax",
)  # fmt: skip
_LABEL_RE = re.compile(
    r"(?<!\w)(?:" + "|".join(re.escape(label) for label in _REGISTRY_LABELS) + r")(?!\w)",
    re.IGNORECASE,
)
_NUMBER_AFTER_LABEL = re.compile(r"\d[\d \t./()-]{0,40}")
_PHONE_LABELS = (
    "tel", "telephone", "phone", "call", "mobile", "mob", "cell", "hotline", "whatsapp", "fon",
    "telefon", "tél", "teléfono", "telefono", "telefone", "móvil", "cel", "ফোন", "মোবাইল",
    "হটলাইন",
)  # fmt: skip
_PHONE_LABEL_RE = re.compile(
    r"(?:(?<!\w)(?:" + "|".join(re.escape(label) for label in _PHONE_LABELS) + r")(?!\w)|☎|📞)",
    re.IGNORECASE,
)


def ascii_digits(text: str) -> str:
    """Map every Unicode decimal digit (Bengali, Arabic-Indic, ...) to ASCII."""
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.decimal(char)) if not char.isascii() and char.isdecimal() else char
        for char in text
    )


def _blank(chars: list[str], start: int, end: int) -> None:
    chars[start:end] = " " * (end - start)


def prefilter(text: str) -> str:
    """Return ``text`` with dates, decimals, prices and registry numbers blanked out."""
    text = ascii_digits(text[:MAX_PHONE_TEXT])
    chars = list(text)
    for pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            _blank(chars, match.start(), match.end())
    for match in _DECIMAL.finditer(text):
        before = text[max(0, match.start() - 5) : match.start()]
        if not _COUNTRY_PREFIX.search(before) and not is_labelled(text, match.start()):
            _blank(chars, match.start(), match.end())
    for label in _LABEL_RE.finditer(text):
        window_end = min(len(text), label.end() + LABEL_LOOKAHEAD)
        digit = next((i for i in range(label.end(), window_end) if text[i].isdigit()), None)
        if digit is None:
            continue
        number = _NUMBER_AFTER_LABEL.match(text, digit)
        _blank(chars, digit, number.end() if number else digit + 1)
    return "".join(chars)


def is_labelled(text: str, start: int) -> bool:
    """Return whether a phone label ends within ``PHONE_LABEL_WINDOW`` chars before ``start``."""
    window = text[max(0, start - PHONE_LABEL_WINDOW) : start]
    return _PHONE_LABEL_RE.search(window) is not None
