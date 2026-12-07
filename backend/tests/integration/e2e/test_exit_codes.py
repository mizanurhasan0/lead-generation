"""Exit codes and hints at the real process boundary (07 section 12.1 and 13; marker ``db``).

Scenario 7 of the handoff: an unreachable database is exit 69 with the "is the database running"
hint, a schema behind head is exit 69 with the ``leadatlas db migrate`` hint, ``leadatlas doctor``
exits 1 when a probe fails, and a usage error never leaks Click's own exit code 2.
"""

import platform
import socket
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from tests.integration.e2e.scenario import E2e
from tests.integration.pipeline.unmigrated import unmigrated_database

pytestmark = pytest.mark.db

MIGRATE_HINT = "Database schema is not current; run `leadatlas db migrate`"
RUNNING_HINT = "is the database running?"
CHROME_PATHS = {
    "Darwin": "/Applications/Google Chrome.app",
    "Linux": "/usr/bin/google-chrome",
}
DOCTOR_LEVELS = frozenset({"ok", "warn", "fail", "skip"})


def unreachable_url(url: str) -> str:
    """``url`` with its port replaced by a loopback port that nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return make_url(url).set(port=port).render_as_string(hide_password=False)


def password_of(url: str) -> str:
    """The password inside a database URL, to prove that it is never printed."""
    return make_url(url).password or ""


def doctor_levels(human_output: str) -> dict[str, str]:
    """The ``doctor`` lines as probe name to level."""
    levels: dict[str, str] = {}
    for line in human_output.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) == 3 and parts[0] in DOCTOR_LEVELS:
            levels[parts[1]] = parts[0]
    return levels


def require_chrome() -> None:
    """Skip where the installed Chrome that ``doctor`` launches is not there."""
    if not Path(CHROME_PATHS.get(platform.system(), "")).exists():
        pytest.skip("leadatlas doctor launches the installed Google Chrome, which is missing here")


async def test_unreachable_database_exits_69_with_the_running_hint(e2e: E2e) -> None:
    e2e.database_url = unreachable_url(e2e.database_url)
    done = await e2e.run("jobs", "list", timeout_s=60)
    assert done.code == 69, done.text
    assert RUNNING_HINT in done.err
    assert done.out == ""  # nothing is reported as a result
    assert password_of(e2e.database_url) not in done.text


async def test_usage_error_is_64_and_unknown_job_is_65(e2e: E2e) -> None:
    usage = await e2e.run("search", "coffee shop")  # no location given
    assert usage.code == 64, usage.text
    assert "--city, --center, --bbox" in usage.err
    unknown = await e2e.run("jobs", "show", "00000000")
    assert unknown.code == 65, unknown.text
    assert "00000000" in unknown.err


async def test_schema_behind_head_exits_69_with_the_migrate_hint(e2e: E2e) -> None:
    async with unmigrated_database(e2e.database_url) as url:
        e2e.database_url = url
        done = await e2e.run("jobs", "list", timeout_s=60)
    assert done.code == 69, done.text
    assert MIGRATE_HINT in done.err
    assert done.out == ""


async def test_db_migrate_takes_a_fresh_database_to_head(e2e: E2e) -> None:
    async with unmigrated_database(e2e.database_url) as url:
        e2e.database_url = url
        before = await e2e.run("db", "migrate", "--check")
        assert before.code == 1, before.text
        assert "run `leadatlas db migrate`" in before.out
        migrated = await e2e.run("db", "migrate", timeout_s=60)
        assert migrated.code == 0, migrated.text
        assert migrated.out.startswith("migrated None -> ")
        after = await e2e.run("db", "migrate", "--check")
        assert after.code == 0, after.text
        assert after.out.startswith("schema at head (")
        listed = await e2e.run("jobs", "list")  # the runtime opens once the schema is current
        assert listed.code == 0, listed.text


@pytest.mark.usefixtures("guard")  # doctor launches the installed Chrome
async def test_doctor_exits_1_when_a_probe_fails_and_hides_the_password(e2e: E2e) -> None:
    require_chrome()
    e2e.database_url = unreachable_url(e2e.database_url)
    secret = password_of(e2e.database_url)
    done = await e2e.run("doctor", "--offline", timeout_s=90)
    assert done.code == 1, done.text
    levels = doctor_levels(done.out)
    assert levels["database"] == "fail"
    assert levels["migrations"] == "fail"
    assert "unreachable" in done.out
    assert secret not in done.text
    as_json = await e2e.run("--json", "doctor", "--offline", timeout_s=90)
    assert as_json.code == 1, as_json.text
    assert as_json.out.startswith('{"ok": false, "checks": [')
    assert secret not in as_json.text


@pytest.mark.usefixtures("guard")  # doctor launches the installed Chrome
async def test_doctor_passes_offline_against_a_migrated_database(e2e: E2e) -> None:
    require_chrome()
    done = await e2e.run("doctor", "--offline", timeout_s=90)
    assert done.code == 0, done.text
    assert doctor_levels(done.out) == {
        "python": "ok",
        "settings": "ok",
        "database": "ok",
        "migrations": "ok",
        "chrome": "ok",
        "export_dir": "ok",
        "dns": "skip",  # --offline: the DNS probe is the one that would ask a resolver
    }
    as_json = await e2e.run("--json", "doctor", "--offline", timeout_s=90)
    assert as_json.code == 0, as_json.text
    assert '"ok": true' in as_json.out
