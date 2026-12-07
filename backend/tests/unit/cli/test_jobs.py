"""``jobs list | show | cancel | resume`` and ``export`` (C9, C14)."""

import asyncio
import json
import uuid
from pathlib import Path

from leadatlas.domain import JobId, JobStatus, StopReason
from tests.fakes.factories import make_job_spec
from tests.fakes.repos_store import JobState
from tests.unit.cli.conftest import SENTINEL, Invoke, assert_clean
from tests.unit.cli.fakes import FakeRuntime, Outcome

SEARCH = ["search", "dentist", "--city", "Dhaka", "-y"]


def _add_job(fake: FakeRuntime, hex_id: str, status: JobStatus = JobStatus.PENDING) -> JobId:
    job_id = JobId(uuid.UUID(hex_id))
    template = asyncio.run(fake.jobs.create(make_job_spec(), None))
    del fake.store.jobs[template.id]
    progress = template.progress
    reason = StopReason.BLOCKED if status is JobStatus.PARTIAL else None
    fake.store.jobs[job_id] = JobState(
        id=job_id, spec=make_job_spec(), progress=progress, created_at=fake.clock.now(),
        status=status, stop_reason=reason,
        error="secret boom" if status is JobStatus.FAILED else None,
    )  # fmt: skip
    fake.store.cells[job_id] = []
    return job_id


def test_list_and_show(invoke: Invoke) -> None:
    assert invoke(SEARCH).exit_code == 0
    listing = invoke(["jobs", "list"])
    assert listing.exit_code == 0
    assert "00000000  completed" in listing.stdout
    show = invoke(["jobs", "show", "00000000"])
    assert show.exit_code == 0
    assert "Status     completed" in show.stdout
    assert "Location   Dhaka" in show.stdout
    for result in (listing, show):
        assert_clean(result)
    as_json = json.loads(invoke(["--json", "jobs", "list", "--limit", "5"]).stdout)
    assert [j["status"] for j in as_json["jobs"]] == ["completed"]


def test_show_error_only_on_request(fake: FakeRuntime, invoke: Invoke) -> None:
    job_id = _add_job(fake, "3f2a9c1e-0000-0000-0000-000000000000", JobStatus.FAILED)
    plain = invoke(["jobs", "show", "3f2a9c1e"])
    assert "secret boom" not in plain.stdout
    detailed = invoke(["jobs", "show", str(job_id), "--show-error"])
    assert "Error      secret boom" in detailed.stdout
    as_json = json.loads(invoke(["--json", "jobs", "show", "3f2a9c1e", "--show-error"]).stdout)
    assert as_json["error"] == "secret boom"


def test_prefix_resolution(fake: FakeRuntime, invoke: Invoke) -> None:
    """C14: unique prefix works; ambiguous and unknown are 65; malformed is 64."""
    _add_job(fake, "3f2a9c1e-aaaa-0000-0000-000000000000")
    _add_job(fake, "3f2a9c1e-bbbb-0000-0000-000000000000")
    assert invoke(["jobs", "show", "3f2a9c1eaa"]).exit_code == 0
    ambiguous = invoke(["jobs", "show", "3f2a9c1e"])
    assert ambiguous.exit_code == 65
    assert "ambiguous" in ambiguous.stderr
    assert invoke(["jobs", "show", "deadbeef"]).exit_code == 65
    assert invoke(["jobs", "show", str(uuid.UUID(int=99))]).exit_code == 65
    assert invoke(["jobs", "show", "3f2a"]).exit_code == 64
    assert invoke(["jobs", "show", "zzzzzzzz"]).exit_code == 64


def test_cancel(fake: FakeRuntime, invoke: Invoke) -> None:
    pending = _add_job(fake, "11111111-0000-0000-0000-000000000000")
    result = invoke(["jobs", "cancel", "11111111"])
    assert result.exit_code == 0
    assert "cancelled" in result.stdout
    assert fake.store.jobs[pending].status is JobStatus.CANCELLED
    again = invoke(["jobs", "cancel", "11111111"])
    assert again.exit_code == 1
    running = _add_job(fake, "22222222-0000-0000-0000-000000000000", JobStatus.RUNNING)
    requested = invoke(["--json", "jobs", "cancel", "22222222"])
    assert json.loads(requested.stdout) == {
        "job_id": str(running), "status": "running", "cancelled": False,
    }  # fmt: skip


def test_resume_partial_job(fake: FakeRuntime, invoke: Invoke, tmp_path: Path) -> None:
    first = invoke([*SEARCH, "--no-export"])
    assert first.exit_code == 0
    fake.store.jobs[next(iter(fake.store.jobs))].status = JobStatus.PARTIAL
    fake.store.jobs[next(iter(fake.store.jobs))].stop_reason = StopReason.MAX_DURATION
    out = tmp_path / "plumbers.csv"
    result = invoke(["jobs", "resume", "00000000", "--out", str(out)])
    assert result.exit_code == 0, result.stderr
    assert "resume" in fake.log
    assert out.exists()
    assert_clean(result)


def test_resume_of_completed_job_is_a_conflict(invoke: Invoke) -> None:
    assert invoke([*SEARCH, "--no-export"]).exit_code == 0
    result = invoke(["jobs", "resume", "00000000", "--no-export"])
    assert result.exit_code == 1
    assert "cannot be resumed" in result.stderr


def test_resume_of_an_interrupted_running_job_runs_it_directly(
    fake: FakeRuntime, invoke: Invoke
) -> None:
    _add_job(fake, "44444444-0000-0000-0000-000000000000", JobStatus.RUNNING)
    fake.outcome = Outcome(JobStatus.COMPLETED)
    result = invoke(["jobs", "resume", "44444444", "--no-export"])
    assert "resume" not in fake.log
    assert "run" in fake.log
    assert result.exit_code == 0


def test_export_command(invoke: Invoke, tmp_path: Path) -> None:
    """C9 for ``export``; filters reach the repository."""
    assert invoke([*SEARCH, "--no-export"]).exit_code == 0
    out = tmp_path / "hot.ndjson"
    result = invoke(["export", "--job", "00000000", "--has-email", "--min-score", "0",
                     "--profile", "full", "--out", str(out)])  # fmt: skip
    assert result.exit_code == 0, result.stderr
    assert_clean(result)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 0  # no lead has a score, so min-score filters everything out
    result = invoke(["--json", "export", "--job", "00000000", "--include-out-of-area",
                     "--out", str(tmp_path / "all.csv")])  # fmt: skip
    obj = json.loads(result.stdout)
    assert obj["output"]["rows"] == 3
    assert obj["rates"]["leads"] == 3
    assert SENTINEL in (tmp_path / "all.csv").read_text(encoding="utf-8-sig")


def test_export_all_default_name_and_usage(invoke: Invoke, tmp_path: Path) -> None:
    assert invoke([*SEARCH, "--no-export"]).exit_code == 0
    result = invoke(["export", "--all", "--website-kind", "site", "--format", "xlsx"])
    assert result.exit_code == 0, result.stderr
    assert (tmp_path / "leadatlas-leads-all.xlsx").exists()
    assert invoke(["export"]).exit_code == 64
    assert invoke(["export", "--all", "--job", "00000000"]).exit_code == 64
    bad = invoke(["export", "--all", "--min-rating", "9"])
    assert bad.exit_code == 64
    assert "min_rating" in bad.stderr
    named = invoke(["export", "--job", "00000000"])
    assert named.exit_code == 0
    assert (tmp_path / "leadatlas-dentist-dhaka-00000000.csv").exists()
