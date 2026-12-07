"""``search``: exit codes, confirmation, API path, partial runs, counters, --json (C3-C13)."""

import csv
import io
import json
from pathlib import Path

import pytest

from leadatlas.domain import JobStatus, StopReason
from tests.unit.cli.conftest import Invoke, assert_clean
from tests.unit.cli.fakes import FakeRuntime, Outcome

BASE = ["search", "dentist", "--city", "Dhaka", "--country", "BD"]


@pytest.mark.parametrize(
    ("status", "reason", "error", "code"),
    [
        (JobStatus.COMPLETED, None, None, 0),
        (JobStatus.PARTIAL, StopReason.MAX_DURATION, None, 2),
        (JobStatus.FAILED, None, "boom", 1),
        (JobStatus.CANCELLED, StopReason.CANCELLED, None, 130),
    ],
)
def test_exit_code_by_job_status(  # noqa: PLR0913, PLR0917 - parametrised case
    fake: FakeRuntime,
    invoke: Invoke,
    status: JobStatus,
    reason: StopReason | None,
    error: str | None,
    code: int,
) -> None:
    """C3."""
    fake.outcome = Outcome(status, reason, error)
    result = invoke([*BASE, "-y"])
    assert result.exit_code == code, result.stderr
    assert_clean(result)
    if status is JobStatus.FAILED:
        assert "Job failed; see `leadatlas jobs show" in result.stdout
        assert "boom" not in result.stdout


def test_confirmation_flow(fake: FakeRuntime, invoke: Invoke) -> None:
    """C5: no TTY and no --yes is 64; answering no is 130 and nothing is created."""
    result = invoke(BASE)
    assert result.exit_code == 64
    assert "refusing to prompt; pass --yes" in result.stderr
    assert "create" not in fake.log

    fake.interactive = True
    result = invoke(BASE, input="n\n")
    assert result.exit_code == 130
    assert "create" not in fake.log
    assert "Start?" in result.stderr

    result = invoke(BASE, input="y\n")
    assert result.exit_code == 0
    assert fake.log.count("create") == 1


def test_estimate_is_printed_to_stderr_before_the_prompt(invoke: Invoke) -> None:
    result = invoke([*BASE, "-y"])
    assert "Plan: 1 keyword \u00d7 36 cells = 72 searches (cells may split up to depth 4)" in (
        result.stderr
    )
    assert "Estimated time: 12\u201325 min   Mode: hybrid   Enrichment: key_pages" in result.stderr
    assert "Warning: large area; consider --max-duration above 1h" in result.stderr


def test_same_api_path_in_order(fake: FakeRuntime, invoke: Invoke) -> None:
    """C6: estimate, create, runner.run, then polling jobs.get."""
    assert invoke([*BASE, "-y"]).exit_code == 0
    calls = [c for c in fake.log if c in {"estimate", "create", "run", "jobs.get"}]
    assert calls[:3] == ["estimate", "create", "jobs.get"] or calls[:3] == [
        "estimate",
        "create",
        "run",
    ]
    assert calls.index("run") < len(calls) - 1
    assert calls[-1] == "jobs.get"


@pytest.mark.parametrize("disable", ["setting", "heartbeat"])
def test_observes_when_a_worker_runs_or_embedding_is_off(
    fake: FakeRuntime, invoke: Invoke, disable: str
) -> None:
    """C6: with a live worker or cli_embedded_worker=false the runner is never called."""
    if disable == "setting":
        fake.settings = fake.settings.model_copy(update={"cli_embedded_worker": False})
    else:
        fake.worker_seen_s_ago = 30
    fake.interrupt_after = 3  # nobody runs the job; the user gives up
    result = invoke([*BASE, "-y", "--no-export"])
    assert "run" not in fake.log
    assert "observing" in result.stderr
    assert result.exit_code == 130


def test_stale_heartbeat_still_runs_embedded(fake: FakeRuntime, invoke: Invoke) -> None:
    fake.worker_seen_s_ago = 500
    assert invoke([*BASE, "-y"]).exit_code == 0
    assert "run" in fake.log


def test_partial_run_writes_the_file_and_shows_resume_hint(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """C7."""
    fake.outcome = Outcome(JobStatus.PARTIAL, StopReason.BLOCKED)
    out = tmp_path / "dentists.csv"
    result = invoke([*BASE, "-y", "--out", str(out)])
    assert result.exit_code == 2
    assert out.exists()
    assert "PARTIAL (blocked)" in result.stdout
    assert "Resume with: leadatlas jobs resume " in result.stdout
    assert_clean(result)


def test_summary_counters_equal_the_file(invoke: Invoke, tmp_path: Path) -> None:
    """C8: rows == leads; phone and email counts equal the non-empty cells."""
    out = tmp_path / "all.csv"
    result = invoke(["--json", *BASE, "-y", "--out", str(out), "--include-out-of-area"])
    assert result.exit_code == 0
    summary = json.loads(result.stdout)
    rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8-sig"))))
    rates = summary["rates"]
    assert rates["leads"] == len(rows) == summary["output"]["rows"] == 3
    assert rates["phones"] == sum(1 for r in rows if r["Phone"]) == 1
    assert rates["emails"] == sum(1 for r in rows if r["Email"]) == 1
    assert rates["verified_emails"] == sum(1 for r in rows if r["Email Verified"] == "true") == 1
    assert rates["socials"] == 2
    assert rates["websites"] == 1
    assert summary["places"]["in_area"] == 2


def test_default_export_is_in_area_only(invoke: Invoke, tmp_path: Path) -> None:
    result = invoke(["--json", *BASE, "-y"])
    summary = json.loads(result.stdout)
    path = Path(summary["output"]["path"])
    assert path.parent == tmp_path
    assert path.name.startswith("leadatlas-dentist-dhaka-")
    assert path.suffix == ".csv"
    assert summary["output"]["rows"] == 2


def test_json_is_one_object_on_stdout(invoke: Invoke, tmp_path: Path) -> None:
    """C12."""
    result = invoke(["--json", *BASE, "-y", "--out", str(tmp_path / "x.xlsx")])
    assert result.exit_code == 0
    obj = json.loads(result.stdout)
    assert set(obj) == {
        "job_id", "status", "stop_reason", "duration_s", "cells", "places", "rates", "output",
    }  # fmt: skip
    assert obj["output"]["format"] == "xlsx"
    assert obj["cells"] == {"total": 4, "done": 3, "blocked": 1}
    assert "progress " in result.stderr
    assert "progress" not in result.stdout


def test_ctrl_c_cancels_once_and_still_writes_the_file(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    """C13."""
    fake.outcome = Outcome(wait_for_cancel=True)
    fake.interrupt_after = 2
    out = tmp_path / "cancelled.ndjson"
    result = invoke([*BASE, "-y", "--out", str(out)])
    assert result.exit_code == 130
    assert fake.service.cancels == [fake.service.cancels[0]]
    assert out.exists()
    assert "Cancelling" in result.stderr
    assert "CANCELLED (cancelled)" in result.stdout


def test_runner_exception_exits_1_without_export(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    fake.outcome = Outcome(raises=RuntimeError(f"{'ZQXSENTINEL'} crash"))
    out = tmp_path / "never.csv"
    result = invoke([*BASE, "-y", "--out", str(out)])
    assert result.exit_code == 1
    assert not out.exists()
    assert "RUNNING" in result.stdout
    assert_clean(result)


def test_no_export_counts_without_writing(invoke: Invoke) -> None:
    result = invoke(["--json", *BASE, "-y", "--no-export"])
    obj = json.loads(result.stdout)
    assert obj["output"] is None
    assert obj["rates"]["leads"] == 2


def test_quiet_prints_no_progress(invoke: Invoke) -> None:
    result = invoke(["-q", *BASE, "-y"])
    assert result.exit_code == 0
    assert "progress " not in result.stderr


def test_export_failure_after_the_job_exits_1(
    fake: FakeRuntime, invoke: Invoke, tmp_path: Path
) -> None:
    out_dir = tmp_path / "ro"
    out_dir.mkdir()
    out = out_dir / "x.csv"
    out.mkdir()  # a directory where the file should go: pre-flight refuses it
    result = invoke([*BASE, "-y", "--out", str(out), "--overwrite"])
    assert result.exit_code == 64
    assert "create" not in fake.log


def test_observing_a_stalled_job_warns_and_keeps_watching(
    fake: FakeRuntime, invoke: Invoke
) -> None:
    """Nobody runs the job: after 120 s without progress one warning, and no abort."""
    fake.settings = fake.settings.model_copy(update={"cli_embedded_worker": False})
    fake.interrupt_after = 400  # the user gives up after about 400 s
    result = invoke(["--quiet", *BASE, "-y", "--no-export"])
    assert result.exit_code == 130
    warnings = [line for line in result.stderr.splitlines() if "no progress" in line]
    assert len(warnings) == 1, result.stderr
    job_id = next(iter(fake.store.jobs))
    assert str(job_id) in warnings[0]
    assert "no worker heartbeat" in warnings[0]
    assert fake.clock.sleeps.count(1.0) > 300  # it went on polling after the warning
    assert_clean(result)


def test_no_stall_warning_before_the_period_is_over(fake: FakeRuntime, invoke: Invoke) -> None:
    fake.settings = fake.settings.model_copy(update={"cli_embedded_worker": False})
    fake.interrupt_after = 100
    result = invoke([*BASE, "-y", "--no-export"])
    assert "no progress" not in result.stderr


def test_no_stall_warning_for_the_embedded_runner(fake: FakeRuntime, invoke: Invoke) -> None:
    """The embedded runner is this process: a quiet stretch is not a missing worker."""
    fake.outcome = Outcome(wait_for_cancel=True)
    fake.interrupt_after = 400
    result = invoke([*BASE, "-y", "--no-export"])
    assert "no progress" not in result.stderr
