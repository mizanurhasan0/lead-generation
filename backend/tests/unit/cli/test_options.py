"""Option parsing, location exclusivity, usage errors, overwrite guard, format inference."""

from pathlib import Path

import pytest

from leadatlas.cli.exits import UsageProblem
from leadatlas.cli.options import (
    check_target,
    infer_format,
    merge_keywords,
    parse_bbox,
    parse_center,
    parse_duration,
    parse_radius,
    read_keywords_file,
)
from leadatlas.domain import (
    BBoxLocation,
    CityLocation,
    CollectMode,
    EnrichMode,
    ExportFormat,
    RadiusLocation,
)
from tests.unit.cli.conftest import Invoke
from tests.unit.cli.fakes import FakeRuntime

EST = ["estimate", "dentist"]


@pytest.mark.parametrize(
    ("text", "metres"), [("5", 5000), ("5km", 5000), ("800m", 800), ("2.5 KM", 2500), ("100m", 100)]
)
def test_radius(text: str, metres: int) -> None:
    assert parse_radius(text) == metres


@pytest.mark.parametrize("text", ["0", "300km", "99m", "5 miles", "", "-1"])
def test_radius_invalid(text: str) -> None:
    with pytest.raises(UsageProblem, match="--radius"):
        parse_radius(text)


@pytest.mark.parametrize(
    ("text", "seconds"), [("90s", 90), ("45m", 2700), ("2h", 7200), ("600", 600), ("0.5", 1)]
)
def test_duration(text: str, seconds: int) -> None:
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["0", "1d", "abc", "0s"])
def test_duration_invalid(text: str) -> None:
    with pytest.raises(UsageProblem, match="--max-duration"):
        parse_duration(text)


def test_center_and_bbox() -> None:
    assert parse_center("23.78, 90.40") == {"lat": 23.78, "lng": 90.40}
    assert parse_bbox("40.70,-74.02,40.80,-73.93")["max_lng"] == -73.93
    for bad in ("1,2,3", "a,b", "nan,1"):
        with pytest.raises(UsageProblem, match="--center"):
            parse_center(bad)
    with pytest.raises(UsageProblem, match="--bbox"):
        parse_bbox("1,2")


def test_keywords_file(tmp_path: Path) -> None:
    path = tmp_path / "kw.txt"
    path.write_text("# comment\ncafe\n\n  coffee shop  \ncafe\n", encoding="utf-8")
    assert read_keywords_file(path) == ["cafe", "coffee shop", "cafe"]
    assert merge_keywords(["tea", "cafe"], read_keywords_file(path)) == [
        "tea",
        "cafe",
        "coffee shop",
    ]
    with pytest.raises(UsageProblem, match="--keywords-file"):
        read_keywords_file(tmp_path / "missing.txt")


def test_spec_from_options(fake: FakeRuntime, invoke: Invoke, tmp_path: Path) -> None:
    """C1: options become the expected JobSpec."""
    kw = tmp_path / "kw.txt"
    kw.write_text("coffee shop\n", encoding="utf-8")
    args = [
        "estimate", "cafe", "--keywords-file", str(kw), "--center", "23.7806,90.4074",
        "--radius", "3km", "--country", "BD", "--mode", "fast", "--enrich", "off",
        "--no-verify-emails", "--no-tech", "--max-results", "50", "--max-duration", "30m",
        "--grid-cell-km", "1.5", "--grid-max-depth", "3", "--grid-saturation", "80",
        "--grid-max-cells", "200", "--no-strict-clip", "--score-profile", "agency",
        "--language", "de",
    ]  # fmt: skip
    result = invoke(args)
    assert result.exit_code == 0, result.stderr
    spec = fake.service.spec
    assert spec.keywords == ("cafe", "coffee shop")
    assert isinstance(spec.location, RadiusLocation)
    assert spec.location.radius_m == 3000
    assert spec.country_code == "BD"
    assert (spec.collect_mode, spec.enrich_mode) == (CollectMode.FAST, EnrichMode.OFF)
    assert (spec.verify_emails, spec.detect_tech, spec.max_results) == (False, False, 50)
    assert spec.max_duration_s == 1800
    assert spec.grid.initial_cell_km == 1.5
    assert (spec.grid.max_depth, spec.grid.saturation_threshold) == (3, 80)
    assert (spec.grid.max_cells, spec.grid.strict_clip) == (200, False)
    assert (spec.score_profile, spec.language) == ("agency", "de")
    assert spec.name == "cafe — 23.7806,90.4074 r=3km"
    assert "Plan: 2 keywords" in result.stdout


def test_defaults(fake: FakeRuntime, invoke: Invoke) -> None:
    assert invoke([*EST, "--city", "Dhaka", "--country", "BD"]).exit_code == 0
    spec = fake.service.spec
    assert isinstance(spec.location, CityLocation)
    assert spec.location.country_code == "BD"
    assert (spec.collect_mode, spec.enrich_mode) == (CollectMode.HYBRID, EnrichMode.KEY_PAGES)
    assert (spec.max_duration_s, spec.grid.max_depth, spec.grid.max_cells) == (3600, 4, 400)
    assert spec.name == "dentist — Dhaka"


def test_bbox_location(fake: FakeRuntime, invoke: Invoke) -> None:
    assert invoke([*EST, "--bbox", "40.70,-74.02,40.80,-73.93", "--name", "NYC"]).exit_code == 0
    assert isinstance(fake.service.spec.location, BBoxLocation)
    assert fake.service.spec.name == "NYC"


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        ([], "exactly one of --city, --center, --bbox"),
        (["--city", "Dhaka", "--bbox", "1,2,3,4"], "exactly one of"),
        (["--center", "23.7,90.4"], "--center needs --radius"),
        (["--city", "Dhaka", "--radius", "5"], "--radius needs --center"),
        (["--bbox", "2,2,1,1"], "location.bbox"),
        (["--center", "95,0", "--radius", "5"], "center.lat"),
        (["--city", "Dhaka", "--country", "bd"], "country_code"),
        (["--city", "Dhaka", "--max-duration", "soon"], "--max-duration"),
    ],
)
def test_location_and_validation_errors_exit_64(
    invoke: Invoke, args: list[str], needle: str
) -> None:
    """C1, C2: invalid values exit 64 with the field named."""
    result = invoke([*EST, *args])
    assert result.exit_code == 64
    assert needle in result.stderr


def test_keyword_rules(invoke: Invoke) -> None:
    assert "at least one keyword" in invoke(["estimate", "--city", "Dhaka"]).stderr
    result = invoke(["estimate", "x", "--city", "Dhaka"])
    assert result.exit_code == 64
    assert "keywords" in result.stderr


def test_unknown_option_is_64_not_2(invoke: Invoke) -> None:
    """C4."""
    result = invoke(["search", "--bogus"])
    assert result.exit_code == 64
    assert "No such option" in result.stderr
    assert invoke(["jobs", "list", "--limit", "0"]).exit_code == 64
    assert invoke(["no-such-command"]).exit_code == 64


def test_overwrite_guard_before_create(fake: FakeRuntime, invoke: Invoke, tmp_path: Path) -> None:
    """C10."""
    out = tmp_path / "exists.csv"
    out.write_text("old", encoding="utf-8")
    result = invoke(["search", "dentist", "--city", "Dhaka", "-y", "--out", str(out)])
    assert result.exit_code == 64
    assert "--overwrite" in result.stderr
    assert "create" not in fake.log
    assert out.read_text(encoding="utf-8") == "old"
    ok = invoke(["search", "dentist", "--city", "Dhaka", "-y", "--out", str(out), "--overwrite"])
    assert ok.exit_code == 0
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")


def test_missing_directory_is_64(invoke: Invoke, tmp_path: Path) -> None:
    result = invoke(["search", "x1", "--city", "D", "-y", "--out", str(tmp_path / "no" / "f.csv")])
    assert result.exit_code == 64
    assert "does not exist" in result.stderr


@pytest.mark.parametrize(
    ("out", "fmt", "expected"),
    [
        ("a.xlsx", None, ExportFormat.XLSX),
        ("a.ndjson", None, ExportFormat.JSON),
        ("a.jsonl", None, ExportFormat.JSON),
        ("a.JSON", None, ExportFormat.JSON),
        ("a.txt", None, ExportFormat.CSV),
        (None, None, ExportFormat.CSV),
        (None, ExportFormat.XLSX, ExportFormat.XLSX),
        ("a.out", ExportFormat.JSON, ExportFormat.JSON),
    ],
)
def test_format_inference(
    out: str | None, fmt: ExportFormat | None, expected: ExportFormat
) -> None:
    """C11."""
    assert infer_format(None if out is None else Path(out), fmt) is expected


def test_format_conflict_is_a_usage_error(invoke: Invoke, tmp_path: Path) -> None:
    with pytest.raises(UsageProblem, match="conflicts"):
        infer_format(Path("a.csv"), ExportFormat.XLSX)
    args = ["search", "dentist", "--city", "D", "-y", "--out", str(tmp_path / "a.csv")]
    result = invoke([*args, "--format", "xlsx"])
    assert result.exit_code == 64


def test_check_target(tmp_path: Path) -> None:
    assert check_target(tmp_path / "new.csv", overwrite=False) == tmp_path / "new.csv"
    with pytest.raises(UsageProblem, match="is a directory"):
        check_target(tmp_path, overwrite=True)
