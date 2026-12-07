"""Output files of the CLI: defaults, checks made before a job starts, what is never replaced.

Covers review findings 3, 4 and 8 of 07-export-cli: the printed ``jobs resume`` hint works
although its default file already exists, an unusable output path is refused before any job is
created or resumed, ``export --all`` keeps the in-area default, and a file that appears at
``--out`` during a run is kept.
"""

import csv
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from leadatlas.domain import JobStatus, LeadFilter, LeadView, StopReason
from tests.unit.cli.conftest import Invoke
from tests.unit.cli.fakes import FakeRuntime, Outcome

SEARCH = ["search", "dentist", "--city", "Dhaka", "-y"]
SEARCH_DEFAULT = "leadatlas-dentist-dhaka-00000000.csv"
ALL_DEFAULT = "leadatlas-leads-all.csv"


def _plant(path: Path) -> None:
    """Put a file of someone else's at ``path``."""
    path.write_bytes(b"appeared meanwhile")


def _rows(path: Path) -> list[dict[str, str]]:
    """The data records of a CSV file."""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _names(directory: Path) -> list[str]:
    """The visible entries of ``directory`` (temporary files are hidden, and gone after a run)."""
    return sorted(p.name for p in directory.iterdir() if not p.name.startswith("."))


def test_printed_resume_hint_works_with_the_default_file(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """Finding 4: ``jobs resume <id>`` replaces the job's own default file instead of failing."""
    fake.outcome = Outcome(JobStatus.PARTIAL, StopReason.MAX_DURATION)
    first = invoke(SEARCH)
    assert first.exit_code == 2
    hint = next(line for line in first.stdout.splitlines() if line.startswith("Resume with:"))
    default = tmp_path / SEARCH_DEFAULT
    assert default.exists()
    fake.outcome = Outcome(JobStatus.COMPLETED)
    resumed = invoke(hint.removeprefix("Resume with: leadatlas ").split())
    assert resumed.exit_code == 0, resumed.stderr
    assert len(_rows(default)) == 2  # the file of the resumed run, in-area leads only
    assert _names(tmp_path) == [SEARCH_DEFAULT]


def test_export_of_a_job_needs_overwrite_for_the_jobs_default_file(
    invoke: Invoke, tmp_path: Path
) -> None:
    """Review F4: ``export --job`` uses the file ``search`` wrote for that job, and an existing
    file needs ``--overwrite`` (07 section 13). The file is replaced only when it is given, or
    another one is named with ``--out``."""
    assert invoke(SEARCH).exit_code == 0
    default = tmp_path / SEARCH_DEFAULT
    compact = default.read_bytes()
    refused = invoke(["export", "--job", "00000000", "--profile", "full"])
    assert refused.exit_code == 64
    assert "--overwrite" in refused.stderr
    assert default.read_bytes() == compact
    replaced = invoke(["export", "--job", "00000000", "--profile", "full", "--overwrite"])
    assert replaced.exit_code == 0, replaced.stderr
    assert len(_rows(default)[0]) == 79
    elsewhere = tmp_path / "full.csv"
    named = invoke(["export", "--job", "00000000", "--profile", "full", "--out", str(elsewhere)])
    assert named.exit_code == 0, named.stderr
    assert len(_rows(elsewhere)[0]) == 79
    assert _names(tmp_path) == sorted([SEARCH_DEFAULT, "full.csv"])


def test_named_out_of_a_job_still_needs_overwrite(invoke: Invoke, tmp_path: Path) -> None:
    """Only the job's own default file is replaced; a file named with ``--out`` is kept."""
    out = tmp_path / "mine.csv"
    assert invoke([*SEARCH, "--out", str(out)]).exit_code == 0
    again = invoke(["export", "--job", "00000000", "--out", str(out)])
    assert again.exit_code == 64
    assert "--overwrite" in again.stderr


def test_all_default_file_still_needs_overwrite(invoke: Invoke, tmp_path: Path) -> None:
    """``--all`` has no job of its own, so an existing default file is kept (C10)."""
    (tmp_path / ALL_DEFAULT).write_text("mine", encoding="utf-8")
    result = invoke(["export", "--all"])
    assert result.exit_code == 64
    assert (tmp_path / ALL_DEFAULT).read_text(encoding="utf-8") == "mine"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_unwritable_default_directory_fails_before_create(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """Finding 4: no PENDING job is created when the default output cannot be written."""
    tmp_path.chmod(0o500)
    try:
        result = invoke(SEARCH)
    finally:
        tmp_path.chmod(0o700)
    assert result.exit_code == 64
    assert "not writable" in result.stderr
    assert "create" not in fake.log
    assert fake.store.jobs == {}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_unwritable_default_directory_fails_before_resume(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """Finding 4, for ``jobs resume``: refused before the job is resumed."""
    assert invoke([*SEARCH, "--no-export"]).exit_code == 0
    job = fake.store.jobs[next(iter(fake.store.jobs))]
    job.status, job.stop_reason = JobStatus.PARTIAL, StopReason.MAX_DURATION
    tmp_path.chmod(0o500)
    try:
        result = invoke(["jobs", "resume", "00000000"])
    finally:
        tmp_path.chmod(0o700)
    assert result.exit_code == 64
    assert "not writable" in result.stderr
    assert "resume" not in fake.log


def test_export_all_defaults_to_in_area_leads(invoke: Invoke, tmp_path: Path) -> None:
    """Finding 3 (W2-3): ``--all`` exports in-area leads only, unless ``--include-out-of-area``.

    Two of the scripted leads are in area and one is not; ``in_area`` without a job spans every
    job a lead is linked to (the contract suite checks that rule against PostgreSQL).
    """
    assert invoke(SEARCH).exit_code == 0
    out = tmp_path / "all.csv"
    for args, expected in ((["--all"], 2), (["--all", "--include-out-of-area"], 3)):
        result = invoke(["--json", "export", *args, "--out", str(out), "--overwrite"])
        assert result.exit_code == 0, result.stderr
        summary = json.loads(result.stdout)
        assert summary["output"]["rows"] == summary["rates"]["leads"] == expected
        assert len(_rows(out)) == expected


def test_overlong_out_name_is_refused_before_the_job(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """A name with no room for the temporary file next to it is a usage error, before any job
    runs; the longest accepted name still leaves room for that file.

    The export writes ``.<name>.<token>.part`` next to ``--out``; a 245-byte name cannot hold it
    on a filesystem that allows 255 bytes per name, and the job would have run for nothing.
    """
    unwritable = tmp_path / ("a" * 241 + ".csv")  # 245 bytes
    result = invoke([*SEARCH, "--out", str(unwritable)])
    assert result.exit_code == 64
    assert "file name is too long" in result.stderr
    assert "create" not in fake.log
    over_limit = tmp_path / ("a" * 197 + ".csv")  # 201 bytes: one over the limit
    assert invoke([*SEARCH, "--out", str(over_limit)]).exit_code == 64
    fits = tmp_path / ("a" * 196 + ".csv")  # 200 bytes
    assert invoke([*SEARCH, "--out", str(fits)]).exit_code == 0
    assert fits.exists()
    assert _names(tmp_path) == [fits.name]  # nothing of the refused runs, no temporary file


def test_a_file_that_appears_during_the_run_is_kept_and_reported(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """Finding 8: the overwrite guard is checked again when the file is published."""
    out = tmp_path / "late.csv"
    stream = fake.businesses.stream

    async def stream_after_a_conflict(flt: LeadFilter) -> AsyncIterator[LeadView]:
        _plant(out)
        async for lead in stream(flt):
            yield lead

    fake.businesses.stream = stream_after_a_conflict  # type: ignore[method-assign]  # test double
    result = invoke([*SEARCH, "--out", str(out)])
    assert result.exit_code == 1
    assert f"Export failed: {out} appeared during the run; pass --overwrite to replace it" in (
        result.stderr
    )
    assert out.read_bytes() == b"appeared meanwhile"
    assert _names(tmp_path) == ["late.csv"]


@pytest.mark.skipif(os.name != "posix", reason="needs symbolic links")
def test_a_dangling_symlink_at_out_is_refused_before_the_job(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """Review F3: a dangling symlink at ``--out`` is an existing file, not free space. The job
    must not run and then fail at the end with "appeared during the run"."""
    out = tmp_path / "late.csv"
    target = tmp_path / "missing.csv"
    out.symlink_to(target)
    result = invoke([*SEARCH, "--out", str(out)])
    assert result.exit_code == 64
    assert "--overwrite" in result.stderr
    assert "create" not in fake.log
    assert out.is_symlink() and not target.exists()
    # With --overwrite the link itself is replaced; its (missing) target is not created.
    replaced = invoke([*SEARCH, "--out", str(out), "--overwrite"])
    assert replaced.exit_code == 0, replaced.stderr
    assert not out.is_symlink()
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    assert not target.exists()
    assert _names(tmp_path) == ["late.csv"]


@pytest.mark.skipif(os.name != "posix", reason="needs symbolic links")
def test_overwrite_replaces_a_symlink_not_its_target(invoke: Invoke, tmp_path: Path) -> None:
    """With ``--overwrite`` the link itself gives way to the export; what it points at is not
    written through."""
    theirs = tmp_path / "theirs.csv"
    theirs.write_bytes(b"someone else's data")
    out = tmp_path / "mine.csv"
    out.symlink_to(theirs)
    result = invoke([*SEARCH, "--out", str(out), "--overwrite"])
    assert result.exit_code == 0, result.stderr
    assert not out.is_symlink()
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    assert theirs.read_bytes() == b"someone else's data"
    assert _names(tmp_path) == ["mine.csv", "theirs.csv"]
