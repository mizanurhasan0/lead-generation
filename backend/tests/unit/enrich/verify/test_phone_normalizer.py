"""``LibPhoneNormalizer`` (04-enrich.md section 8)."""

import pytest
from phonenumbers import PhoneNumberType

from leadatlas.domain import PhoneLineType
from leadatlas.enrich.verify import LibPhoneNormalizer
from leadatlas.enrich.verify.phone import line_type

NORMALIZER = LibPhoneNormalizer()


@pytest.mark.parametrize(
    ("number_type", "expected"),
    [
        (PhoneNumberType.FIXED_LINE, PhoneLineType.FIXED_LINE),
        (PhoneNumberType.MOBILE, PhoneLineType.MOBILE),
        (PhoneNumberType.FIXED_LINE_OR_MOBILE, PhoneLineType.FIXED_OR_MOBILE),
        (PhoneNumberType.TOLL_FREE, PhoneLineType.TOLL_FREE),
        (PhoneNumberType.PREMIUM_RATE, PhoneLineType.PREMIUM_RATE),
        (PhoneNumberType.SHARED_COST, PhoneLineType.SHARED_COST),
        (PhoneNumberType.VOIP, PhoneLineType.VOIP),
        (PhoneNumberType.UAN, PhoneLineType.UAN),
        (PhoneNumberType.PAGER, PhoneLineType.PAGER),
        (PhoneNumberType.PERSONAL_NUMBER, PhoneLineType.UNKNOWN),
        (PhoneNumberType.VOICEMAIL, PhoneLineType.UNKNOWN),
        (PhoneNumberType.UNKNOWN, PhoneLineType.UNKNOWN),
    ],
)
def test_line_type_table(number_type: int, expected: PhoneLineType) -> None:
    assert line_type(number_type) is expected


@pytest.mark.parametrize(
    ("raw", "region", "e164", "country", "kind"),
    [
        ("01712-345678", "BD", "+8801712345678", "BD", PhoneLineType.MOBILE),
        ("+49 30 1234567", None, "+49301234567", "DE", PhoneLineType.FIXED_LINE),
        ("(512) 555-0100", "US", "+15125550100", "US", PhoneLineType.FIXED_OR_MOBILE),
        ("0800 123 4567", "GB", "+448001234567", "GB", PhoneLineType.TOLL_FREE),
        ("০১৭১২৩৪৫৬৭৮", "BD", "+8801712345678", "BD", PhoneLineType.MOBILE),
        ("tel:+8801712345678", None, "+8801712345678", "BD", PhoneLineType.MOBILE),
    ],
)
def test_phone_normalizer_types(
    raw: str, region: str | None, e164: str, country: str, kind: PhoneLineType
) -> None:
    number = NORMALIZER.normalize(raw, region)
    assert number is not None
    assert (number.e164, number.country_code, number.line_type) == (e164, country, kind)
    assert number.is_valid


def test_phone_normalizer_edge_cases() -> None:
    # 00 international prefix without a region
    zero = NORMALIZER.normalize("0049 30 1234567", None)
    assert zero is not None
    assert zero.e164 == "+49301234567"
    # extension dropped
    ext = NORMALIZER.normalize("+49 30 1234567 ext. 12", None)
    assert ext is not None
    assert ext.e164 == "+49301234567"
    # possible but not valid: kept, flagged invalid, line type unknown
    invalid = NORMALIZER.normalize("+1 555 012 3456", "US")
    assert invalid is not None
    assert not invalid.is_valid
    assert invalid.line_type is PhoneLineType.UNKNOWN
    # non-geographic (+800) uses the default region; without one it is dropped
    universal = NORMALIZER.normalize("+800 1234 5678", "DE")
    assert universal is not None
    assert universal.country_code == "DE"
    assert NORMALIZER.normalize("+800 1234 5678", None) is None
    # junk
    assert NORMALIZER.normalize("1234", "DE") is None
    assert NORMALIZER.normalize("x" * 41, "DE") is None
    assert NORMALIZER.normalize("phone: none 12345", None) is None
    assert NORMALIZER.normalize("0049 abc 12345", None) is None
    assert NORMALIZER.normalize("+49 1", None) is None
    assert NORMALIZER.normalize("030 1234567", "de") is not None
