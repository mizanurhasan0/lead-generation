"""E1-E3: byte-identical CSV and NDJSON, and the XLSX cell dump, for the six fixture leads."""

import json
from pathlib import Path

import pytest

from leadatlas.domain import ExportFormat, ExportProfile
from tests.unit.export.fixture_leads import fixture_leads
from tests.unit.export.helpers import export_bytes, xlsx_dump, xlsx_has_formula

GOLDEN = Path(__file__).parent / "golden"
PROFILES = [ExportProfile.COMPACT, ExportProfile.FULL]


@pytest.mark.parametrize("profile", PROFILES)
async def test_csv_is_byte_identical_to_golden(profile: ExportProfile) -> None:
    rows, data = await export_bytes(fixture_leads(), ExportFormat.CSV, profile)
    assert rows == 6
    assert data == (GOLDEN / f"{profile.value}.csv").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    assert data.count(b"\r\n") == 7
    assert data.endswith(b"\r\n")
    assert b"\n" not in data.replace(b"\r\n", b"")


@pytest.mark.parametrize("profile", PROFILES)
async def test_ndjson_is_byte_identical_to_golden(profile: ExportProfile) -> None:
    rows, data = await export_bytes(fixture_leads(), ExportFormat.JSON, profile)
    assert rows == 6
    assert data == (GOLDEN / f"{profile.value}.ndjson").read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    assert data.count(b"\n") == 6


@pytest.mark.parametrize("profile", PROFILES)
async def test_xlsx_cells_equal_golden_dump(profile: ExportProfile) -> None:
    rows, data = await export_bytes(fixture_leads(), ExportFormat.XLSX, profile)
    assert rows == 6
    golden = json.loads((GOLDEN / f"{profile.value}.xlsx.json").read_text(encoding="utf-8"))
    assert json.loads(json.dumps(xlsx_dump(data))) == golden
    assert not xlsx_has_formula(data)
    assert b"hyperlink" not in data.lower()


async def test_unknown_values_are_empty_not_sentinels() -> None:
    """E11: the lead with nothing known exports empty fields, empty cells and null."""
    unknown = [fixture_leads()[3]]
    _, csv_data = await export_bytes(unknown, ExportFormat.CSV, ExportProfile.FULL)
    _, nd = await export_bytes(unknown, ExportFormat.JSON, ExportProfile.FULL)
    _, xl = await export_bytes(unknown, ExportFormat.XLSX, ExportProfile.FULL)
    for data in (csv_data, nd):
        assert b"None" not in data
        assert b"N/A" not in data
    record = csv_data.decode("utf-8-sig").split("\r\n")[1]
    assert record.startswith('"Unknown Shop",,,,,,,,"none",,')
    obj = json.loads(nd)
    assert obj["phone"] is None
    assert obj["email"] is None
    assert obj["score"] is None
    cells = xlsx_dump(xl)["sheets"][0]["rows"][1]
    assert cells[2][0] is None
    assert cells[14][0] is None
