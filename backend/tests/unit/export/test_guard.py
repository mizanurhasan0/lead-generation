"""Formula-injection guard and Excel text preservation (07 §3.2; E6, E8 for the encoder)."""

import pytest

from leadatlas.export import decode_csv_text, encode_csv_text
from leadatlas.export.guard import DIGITY_MAX_LEN

INJECTIONS = [
    '=HYPERLINK("http://x","y")',
    "+SUM(1)",
    "-2+3",
    "@SUM(A1)",
    "=1",
    " =1",
    "\u00a0=1",
    "\uff1d1",
    "\uff0b1",
    "\uff0d1",
    "\uff201",
    "cmd|' /C calc'!A0",
    "=cmd|' /C calc'!A0",
    "+cmd|' /C calc'!A0",
    "  @msexcel|'\\..\\..\\calc'!''",
]


@pytest.mark.parametrize("value", INJECTIONS)
@pytest.mark.parametrize("excel_text", [True, False])
def test_injections_get_one_apostrophe(value: str, *, excel_text: bool) -> None:
    out = encode_csv_text(value, excel_text=excel_text)
    assert out == "'" + value
    assert decode_csv_text(out) == value


@pytest.mark.parametrize(
    "value",
    ["+8801712345678", "01712345678", "17361742478123456789", "01234", "24/7", "02 555-0100 (3)"],
)
def test_numeric_looking_text_is_wrapped_or_bare(value: str) -> None:
    wrapped = encode_csv_text(value, excel_text=True)
    assert wrapped == f'="{value}"'
    assert decode_csv_text(wrapped) == value
    assert encode_csv_text(value, excel_text=False) == value
    assert decode_csv_text(value) == value


@pytest.mark.parametrize(
    "value", ["Acme Dental", "{json}", "[1,2]", "a=b", "mail@x.example", "'quoted", "", "-"]
)
def test_plain_text_is_unchanged(value: str) -> None:
    expected = "'-" if value == "-" else value
    assert encode_csv_text(value, excel_text=True) == expected
    assert decode_csv_text(expected) == value


def test_digity_length_limit() -> None:
    longest = "1" * DIGITY_MAX_LEN
    assert encode_csv_text(longest, excel_text=True) == f'="{longest}"'
    too_long = "1" * (DIGITY_MAX_LEN + 1)
    assert encode_csv_text(too_long, excel_text=True) == too_long


def test_negative_number_text_is_guarded_but_numbers_never_reach_the_guard() -> None:
    # A text cell "-90.4125" is digit-like only without the sign, so it is guarded; real
    # coordinates are FLOAT cells written by the number formatter (see test_writers).
    assert encode_csv_text("-90.4125", excel_text=True) == "'-90.4125"


def test_decode_leaves_unrelated_shapes_alone() -> None:
    assert decode_csv_text('="abc"') == '="abc"'
    assert decode_csv_text('="') == '="'
    assert decode_csv_text("'plain") == "'plain"
    assert decode_csv_text("''=x") == "''=x"
    # The documented ambiguity: an original "'=x" is written unchanged and decodes to "=x".
    assert encode_csv_text("'=x", excel_text=True) == "'=x"
    assert decode_csv_text("'=x") == "=x"


# The reviewer's probe cases of the T2.3 review, each with the field content 07 §3.2 prescribes.
PROBE_CASES: list[tuple[str, str]] = [
    ("=1", "'=1"),
    ("+1", '="+1"'),
    ("-1", "'-1"),
    ("@a", "'@a"),
    ("\uff1d1", "'\uff1d1"),
    ("\uff0b1", "'\uff0b1"),
    ("\uff0d1", "'\uff0d1"),
    ("\uff20a", "'\uff20a"),
    (" =1", "' =1"),
    ("\u00a0=1", "'\u00a0=1"),
    # Only a space or a no-break space is a leading blank (07 §3.2); an ideographic or a
    # zero-width space is text to a spreadsheet, so such values are written as they are.
    ("\u3000=1", "\u3000=1"),
    ("\u200b=1", "\u200b=1"),
    ("cmd|' /C calc'!A0", "'cmd|' /C calc'!A0"),
    ("=cmd|' /C calc'!A0", "'=cmd|' /C calc'!A0"),
    ("a|b!c", "'a|b!c"),
    ("+8801712345678", '="+8801712345678"'),
    ("+1+1", '="+1+1"'),
    ("1-1", '="1-1"'),
    ("24/7", '="24/7"'),
    ("0012", '="0012"'),
    ("-90.4125", "'-90.4125"),
    ('"=1"', '"=1"'),
    ('=""+1""', '\'=""+1""'),
    (";=1", ";=1"),
    ("%0A=1", "%0A=1"),
    ('{"a":1}', '{"a":1}'),
    ("1e5", "1e5"),
    ("1,234", "1,234"),
]


@pytest.mark.parametrize(("value", "field"), PROBE_CASES)
def test_probe_cases(value: str, field: str) -> None:
    """Each field is plain text, a guarded value or a constant text formula, and still decodes."""
    assert encode_csv_text(value, excel_text=True) == field
    assert decode_csv_text(field) == value


def test_an_apostrophe_before_a_trigger_is_the_one_documented_ambiguity() -> None:
    """A value that itself starts with ``'=`` is not a trigger, so it is written unchanged and
    reads back without its apostrophe (accepted in 07 §3.2)."""
    assert encode_csv_text("'=1", excel_text=True) == "'=1"
    assert decode_csv_text("'=1") == "=1"
