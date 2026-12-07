"""``enrich-site``, ``doctor``, ``canary``, ``db migrate``, ``user`` and global behaviour."""

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from leadatlas.cli.runtime import CheckLevel
from leadatlas.domain import CanaryOutcome, ContactKind, FetchStatus, GeoArea, GeoPoint
from tests.fakes.factories import make_area, make_website_profile
from tests.unit.cli.conftest import SENTINEL, Invoke, assert_clean, failing_site, sentinel_leads
from tests.unit.cli.fakes import FakeRuntime

URL = "https://www.acme.example/"


def _with_site(fake: FakeRuntime, **overrides: object) -> None:
    site = sentinel_leads()[0].site
    assert site is not None
    fake.crawler._profiles[URL] = site.model_copy(update=overrides)


def test_enrich_site_prints_counts_only(fake: FakeRuntime, invoke: Invoke) -> None:
    """C9 for ``enrich-site`` without ``--show-values``."""
    _with_site(fake)
    result = invoke(["enrich-site", URL, "--mode", "deep", "--country", "BD"])
    assert result.exit_code == 0, result.stderr
    assert "Fetch      http   pages 1   mismatch no" in result.stdout
    assert "email 1, phone 0, social 1   social platforms: facebook 1" in result.stdout
    assert_clean(result)
    call = fake.crawler.calls[-1]
    assert call.hints.name == "acme"
    assert call.hints.country_code == "BD"
    as_json = json.loads(invoke(["--json", "enrich-site", URL]).stdout)
    assert as_json["contacts"] == {
        "email": 1,
        "phone": 0,
        "social": 1,
        "platforms": {"facebook": 1},
    }
    assert "values" not in as_json


def test_enrich_site_show_values_is_explicit(fake: FakeRuntime, invoke: Invoke) -> None:
    _with_site(fake)
    result = invoke(["enrich-site", URL, "--show-values"])
    assert SENTINEL.lower() in result.stdout
    as_json = json.loads(invoke(["--json", "enrich-site", URL, "--show-values"]).stdout)
    assert {v["kind"] for v in as_json["values"]} == {ContactKind.EMAIL, ContactKind.SOCIAL}


def test_enrich_site_failure_and_usage(fake: FakeRuntime, invoke: Invoke) -> None:
    _with_site(fake, **failing_site(), contacts=())
    failed = invoke(["enrich-site", URL])
    assert failed.exit_code == 1
    assert_clean(failed)
    fake.crawler._profiles[URL] = make_website_profile(
        "acme.example", fetch_status=FetchStatus.RENDERED
    )
    assert invoke(["enrich-site", URL, "--name", "Acme", "--category", "Dentist"]).exit_code == 0
    assert invoke(["enrich-site", "ftp://acme.example"]).exit_code == 64
    assert invoke(["enrich-site", URL, "--mode", "off"]).exit_code == 64
    bad_phone = invoke(["enrich-site", URL, "--phone", "12345"])
    assert bad_phone.exit_code == 64
    assert "phone_e164" in bad_phone.stderr


def _settings_with_secret(fake: FakeRuntime) -> None:
    fake.settings = fake.settings.model_copy(update={"secret_key": SecretStr("k" * 40)})


def test_doctor_all_ok(fake: FakeRuntime, invoke: Invoke) -> None:
    _settings_with_secret(fake)
    result = invoke(["doctor"])
    assert result.exit_code == 0, result.stdout
    names = [line.split()[1] for line in result.stdout.splitlines()]
    assert names == ["python", "settings", "database", "migrations", "chrome", "export_dir", "dns"]
    assert (fake.tmp_path / "exports").is_dir()


@pytest.mark.parametrize("failing", ["database", "migrations", "chrome", "dns"])
def test_doctor_failing_check(fake: FakeRuntime, invoke: Invoke, failing: str) -> None:
    """C15: each failing fake check gives exit 1 and its hint."""
    _settings_with_secret(fake)
    fake.diagnostics.levels[failing] = CheckLevel.FAIL
    result = invoke(["doctor"])
    assert result.exit_code == 1
    assert f"fail  {failing:<11} {failing} hint" in result.stdout


def test_doctor_warn_is_not_a_failure_and_offline_skips_dns(
    fake: FakeRuntime, invoke: Invoke
) -> None:
    _settings_with_secret(fake)
    fake.diagnostics.levels["dns"] = CheckLevel.FAIL
    fake.diagnostics.levels["chrome"] = CheckLevel.WARN
    result = invoke(["--json", "doctor", "--offline"])
    obj = json.loads(result.stdout)
    assert result.exit_code == 0
    assert obj["ok"] is True
    assert {c["name"]: c["level"] for c in obj["checks"]}["dns"] == "skip"
    assert "dns" not in fake.diagnostics.called


def test_doctor_settings_failures(fake: FakeRuntime, invoke: Invoke) -> None:
    weak = invoke(["doctor"])
    assert weak.exit_code == 1
    assert "LEADATLAS_SECRET_KEY" in weak.stdout
    fake.settings_error = True
    broken = invoke(["doctor"])
    assert broken.exit_code == 1
    assert "skip  database" in broken.stdout


def test_doctor_export_dir_not_writable(fake: FakeRuntime, invoke: Invoke, tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    fake.settings = fake.settings.model_copy(
        update={"secret_key": SecretStr("k" * 40), "export_dir": blocker / "sub"}
    )
    result = invoke(["doctor"])
    assert result.exit_code == 1
    assert "fail  export_dir" in result.stdout


def test_python_check() -> None:
    from leadatlas.cli.commands.doctor import check_python  # noqa: PLC0415 - unit under test

    assert check_python((3, 12)).level is CheckLevel.FAIL
    assert check_python((3, 14)).level is CheckLevel.OK


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (CanaryOutcome.PASS, 0),
        (CanaryOutcome.WARN, 1),
        (CanaryOutcome.FAIL, 1),
        (CanaryOutcome.BLOCKED, 2),
        (CanaryOutcome.ERROR, 2),
        (CanaryOutcome.SKIPPED, 2),
        (None, 2),
    ],
)
def test_canary_exit_codes(
    fake: FakeRuntime, invoke: Invoke, outcome: CanaryOutcome | None, code: int
) -> None:
    fake.canary.outcome = outcome
    result = invoke(["canary"])
    assert result.exit_code == code


def test_canary_overrides(fake: FakeRuntime, invoke: Invoke) -> None:
    area: GeoArea = make_area(center=GeoPoint(lat=23.8, lng=90.4))
    fake.geocoder._cities["sylhet"] = area
    result = invoke(["--json", "canary", "--keyword", "dentist", "--city", "Sylhet"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["outcome"] == "pass"
    used = fake.opened_with[-1]
    assert used.canary_keyword == "dentist"
    assert used.canary_center == GeoPoint(lat=23.8, lng=90.4)
    assert invoke(["canary", "--keyword", "x"]).exit_code == 64
    assert invoke(["canary", "--city", "Atlantis"]).exit_code == 65


def test_db_migrate(fake: FakeRuntime, invoke: Invoke) -> None:
    """C17."""
    assert invoke(["db", "migrate", "--check"]).exit_code == 0
    fake.schema.current = None
    check = invoke(["db", "migrate", "--check"])
    assert check.exit_code == 1
    assert "run `leadatlas db migrate`" in check.stdout
    sql = invoke(["db", "migrate", "--sql"])
    assert sql.stdout.startswith("CREATE TABLE")
    assert fake.schema.upgraded == 0
    applied = invoke(["--json", "db", "migrate"])
    assert applied.exit_code == 0
    assert json.loads(applied.stdout) == {"previous": None, "head": "0001"}
    assert fake.schema.upgraded == 1
    assert invoke(["db", "migrate", "--check", "--sql"]).exit_code == 64


def test_user_commands_are_phase_2(invoke: Invoke) -> None:
    for args in (
        ["user", "create", "--email", "a@b.example"],
        ["user", "set-password", "--email", "a@b.example"],
    ):
        result = invoke(args)
        assert result.exit_code == 64
        assert "not available until Phase 2" in result.stderr


def test_help_lists_every_option_with_defaults(invoke: Invoke) -> None:
    """07 §18.3."""
    search = invoke(["search", "--help"]).stdout
    for option in ("--keywords-file", "--city", "--country", "--center", "--radius", "--bbox",
                   "--language", "--mode", "--enrich", "--verify-emails", "--tech",
                   "--max-results", "--max-duration", "--grid-cell-km", "--grid-max-depth",
                   "--grid-saturation", "--grid-max-cells", "--strict-clip", "--score-profile",
                   "--name", "--out", "--format", "--profile", "--include-out-of-area",
                   "--overwrite", "--no-export", "--yes"):  # fmt: skip
        assert option in search, option
    assert "hybrid" in search
    assert "key_pages" in search
    for command in ("estimate", "export", "enrich-site", "doctor", "canary"):
        assert invoke([command, "--help"]).exit_code == 0
    pairs = [("jobs", "list"), ("jobs", "show"), ("jobs", "cancel"), ("jobs", "resume")]
    pairs += [("db", "migrate"), ("user", "create"), ("user", "set-password")]
    for group, sub in pairs:
        assert invoke([group, sub, "--help"]).exit_code == 0


def test_version_and_no_args(invoke: Invoke) -> None:
    version = invoke(["--version"])
    assert version.exit_code == 0
    assert version.stdout.startswith("leadatlas ")
    assert invoke([]).exit_code == 64
