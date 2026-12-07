"""``LibPhoneNormalizer``: the ``PhoneNormalizer`` port over ``phonenumbers`` (04 section 8)."""

import phonenumbers
from phonenumbers import PhoneNumberFormat, PhoneNumberType

from leadatlas.domain import PhoneLineType, PhoneNumber
from leadatlas.enrich.extract.phone_text import ascii_digits

MAX_RAW_CHARS = 40
MIN_DIGITS = 5
_NON_GEOGRAPHIC = "001"

LINE_TYPES: dict[int, PhoneLineType] = {
    PhoneNumberType.FIXED_LINE: PhoneLineType.FIXED_LINE,
    PhoneNumberType.MOBILE: PhoneLineType.MOBILE,
    PhoneNumberType.FIXED_LINE_OR_MOBILE: PhoneLineType.FIXED_OR_MOBILE,
    PhoneNumberType.TOLL_FREE: PhoneLineType.TOLL_FREE,
    PhoneNumberType.PREMIUM_RATE: PhoneLineType.PREMIUM_RATE,
    PhoneNumberType.SHARED_COST: PhoneLineType.SHARED_COST,
    PhoneNumberType.VOIP: PhoneLineType.VOIP,
    PhoneNumberType.UAN: PhoneLineType.UAN,
    PhoneNumberType.PAGER: PhoneLineType.PAGER,
}
"""``PhoneNumberType`` to ``PhoneLineType``; every type not listed maps to ``UNKNOWN``."""


def line_type(number_type: int) -> PhoneLineType:
    """Map a ``phonenumbers`` number type to ``PhoneLineType`` (unlisted types are UNKNOWN)."""
    return LINE_TYPES.get(number_type, PhoneLineType.UNKNOWN)


def _parse(raw: str, default_region: str | None) -> phonenumbers.PhoneNumber | None:
    try:
        return phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        if default_region is None and raw.startswith("00"):
            try:
                return phonenumbers.parse("+" + raw[2:], None)
            except phonenumbers.NumberParseException:
                return None
        return None


class LibPhoneNormalizer:
    """Normalizes raw phone text to ``PhoneNumber``; pure and stateless.

    A possible-but-invalid number is returned with ``is_valid=False`` (library metadata lags
    new number ranges, and the listing phone must not be lost).
    """

    def normalize(self, raw: str, default_region: str | None) -> PhoneNumber | None:
        """Return the normalized number, or ``None`` when ``raw`` is not a phone number."""
        text = ascii_digits(raw.strip())
        if text[:4].lower() == "tel:":
            text = text[4:].strip()
        if len(text) > MAX_RAW_CHARS or sum(c.isdigit() for c in text) < MIN_DIGITS:
            return None
        region = default_region.upper() if default_region else None
        number = _parse(text, region)
        if number is None or not phonenumbers.is_possible_number(number):
            return None
        number.extension = None
        valid = phonenumbers.is_valid_number(number)
        country = phonenumbers.region_code_for_number(number)
        if country in {None, _NON_GEOGRAPHIC}:
            country = region
        if country is None:
            return None
        return PhoneNumber(
            e164=phonenumbers.format_number(number, PhoneNumberFormat.E164),
            national=phonenumbers.format_number(number, PhoneNumberFormat.NATIONAL),
            country_code=country,
            line_type=line_type(phonenumbers.number_type(number))
            if valid
            else PhoneLineType.UNKNOWN,
            is_valid=valid,
        )
