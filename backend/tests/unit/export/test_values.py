"""Text cleaning, number formatting and canonical cells (07 §2, §2.3; E9, E10)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from leadatlas.domain import ExportProfile, JsonValue
from leadatlas.export import COLUMNS, ColType, ColumnDef, TruncationCounter, clean_text
from leadatlas.export.rows import canonical_cell
from leadatlas.export.values import (
    EXCEL_CELL_LIMIT,
    canonical_float,
    clean_json,
    clean_list,
    format_datetime,
    format_float,
    json_text,
)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("plain", "plain"),
        ("  padded  ", "padded"),
        ("a\r\nb\rc\nd\te", "a b c d e"),
        ("x\x0by\x0cz\x85w", "x y z w"),
        ("line\N{LINE SEPARATOR}para\N{PARAGRAPH SEPARATOR}end", "line para end"),
        ("nul\x00bell\x07del\x7fc1\x9f", "nulbelldelc1"),
        ("bad\ufffe\uffffchars", "badchars"),
        ("lone\ud800surrogate", "lonesurrogate"),
        ("many     spaces", "many spaces"),
        ("\x00\x01  \t", None),
        ("", None),
        ("keep\u00a0nbsp", "keep\u00a0nbsp"),
        # Only the ASCII space is collapsed or stripped; a byte-order mark and an ideographic
        # space are neither controls nor non-characters (07 §2.3 steps 1-2), so they stay.
        ("a\ufeffb", "a\ufeffb"),
        ("\u3000x\u3000", "\u3000x\u3000"),
    ],
)
def test_clean_text(raw: str, clean: str | None) -> None:
    assert clean_text(raw) == clean


def test_clean_text_cuts_to_the_excel_limit() -> None:
    out = clean_text("x" * (EXCEL_CELL_LIMIT + 10))
    assert out is not None
    assert len(out) == EXCEL_CELL_LIMIT - 1
    assert out.endswith("\N{HORIZONTAL ELLIPSIS}")
    assert clean_text("y" * (EXCEL_CELL_LIMIT - 1)) == "y" * (EXCEL_CELL_LIMIT - 1)


@pytest.mark.parametrize(
    ("value", "decimals", "text"),
    [
        (-90.4125, 7, "-90.4125"),
        (0.00001, 7, "0.00001"),
        (-0.0, 7, "0"),
        (4.0, 1, "4"),
        (5.0, 0, "5"),
        (-0.2, 0, "0"),
        (4.5, 1, "4.5"),
        (1e-9, 7, "0"),
        (123456789.25, 2, "123456789.25"),
        (0.1, None, "0.1"),
        (1e-7, None, "0.0000001"),
        (1e22, None, "10000000000000000000000"),
    ],
)
def test_format_float_never_uses_exponents(value: float, decimals: int | None, text: str) -> None:
    out = format_float(value, decimals)
    assert out == text
    assert "e" not in out.lower()


def test_canonical_float() -> None:
    assert canonical_float(-0.0, 2) == 0.0
    assert str(canonical_float(-0.0, 2)) == "0.0"
    assert canonical_float(float("nan"), 2) is None
    assert canonical_float(float("inf"), None) is None
    assert canonical_float(23.74612345678, 7) == 23.7461235


def test_format_datetime_is_utc_seconds() -> None:
    dhaka = timezone(timedelta(hours=6))
    assert format_datetime(datetime(2026, 1, 2, 9, 30, 5, 999_999, tzinfo=dhaka)) == (
        "2026-01-02T03:30:05Z"
    )


def test_clean_list() -> None:
    assert clean_list(("a;b", " ", "\x00", "c\nd")) == ("a,b", "c d")
    assert clean_list(()) is None
    assert clean_list(("\t",)) is None


def test_clean_json_cleans_leaves_and_keys() -> None:
    value: JsonValue = {"k\x00ey": ["a\nb", "  ", 1, 2.5, -0.0, True, None, {"": "dropped"}], "": 1}
    assert clean_json(value) == {"key": ["a b", None, 1, 2.5, 0.0, True, None, {}]}
    assert clean_json(None) is None
    assert clean_json("x\ty") == "x y"


def _col(type_: ColType, decimals: int | None = None) -> ColumnDef:
    return ColumnDef("k", "K", lambda _: None, type_, frozenset({ExportProfile.FULL}), decimals)


def test_canonical_cell_types() -> None:
    assert canonical_cell(_col(ColType.TEXT), " a ") == "a"
    assert canonical_cell(_col(ColType.INT), 7) == 7
    assert canonical_cell(_col(ColType.FLOAT, 1), 3) == 3.0
    assert canonical_cell(_col(ColType.BOOL), False) is False
    assert canonical_cell(_col(ColType.LIST), ()) is None
    assert canonical_cell(_col(ColType.JSON), {}) is None
    assert canonical_cell(_col(ColType.JSON), []) is None
    assert canonical_cell(_col(ColType.JSON), "s") == "s"
    assert canonical_cell(_col(ColType.DATETIME), datetime(2026, 1, 1, tzinfo=UTC)) == (
        "2026-01-01T00:00:00Z"
    )


@pytest.mark.parametrize(
    ("type_", "value"),
    [
        (ColType.INT, True),
        (ColType.INT, 1.5),
        (ColType.TEXT, 3),
        (ColType.BOOL, 1),
        (ColType.FLOAT, True),
        (ColType.LIST, ["a"]),
        (ColType.DATETIME, "2026"),
        (ColType.JSON, ("a",)),
        (ColType.JSON, datetime(2026, 1, 1, tzinfo=UTC)),
    ],
)
def test_wrong_getter_types_raise(type_: ColType, value: object) -> None:
    with pytest.raises(TypeError, match="column k"):
        canonical_cell(_col(type_), value)  # type: ignore[arg-type]


def test_oversized_json_cell_is_truncated_and_counted() -> None:
    counter = TruncationCounter()
    big = {"text": ["x" * 20_000, "y" * 20_000]}
    assert canonical_cell(_col(ColType.JSON), big, counter) == {"truncated": True}
    assert counter.cells == 1
    assert canonical_cell(_col(ColType.JSON), big) == {"truncated": True}
    assert len(json_text({"text": ["x" * 20_000, "y" * 20_000]})) > EXCEL_CELL_LIMIT


def test_contacts_json_limits() -> None:
    from tests.unit.export.fixture_leads import fixture_leads  # noqa: PLC0415 - local fixture

    lead = fixture_leads()[0]
    site = lead.website
    assert site is not None
    long_source = "https://acme.example/" + "p" * 300
    contact = site.contacts[0].model_copy(
        update={"sources": (long_source, "https://b.example/", "https://c.example/")}
    )
    many = tuple(
        contact.model_copy(update={"value": f"m{i:02d}@acme.example", "is_official": False})
        for i in range(30)
    )
    lead = lead.model_copy(update={"website": site.model_copy(update={"contacts": many})})
    col = next(c for c in COLUMNS if c.key == "contacts")
    value = canonical_cell(col, col.getter(lead))
    assert isinstance(value, list)
    assert len(value) == 25
    first = value[0]
    assert isinstance(first, dict)
    assert first["value"] == "m00@acme.example"
    sources = first["sources"]
    assert isinstance(sources, list)
    assert len(sources) == 2
    assert len(str(sources[0])) == 200


def test_text_of_rejects_non_text_cells() -> None:
    from leadatlas.export.writers.base import text_of  # noqa: PLC0415 - unit under test

    assert text_of(ColType.LIST, ("a", "b")) == "a; b"
    with pytest.raises(TypeError, match="text cell holds int"):
        text_of(ColType.TEXT, 3)


def test_format_datetime_rejects_a_naive_datetime() -> None:
    """A naive value would be read as the machine's local time."""
    with pytest.raises(ValueError, match="timezone"):
        format_datetime(datetime(2026, 1, 2, 9, 30, 5))  # noqa: DTZ001 - the point of the test
