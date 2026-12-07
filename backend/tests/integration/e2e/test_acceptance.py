"""Phase 1 acceptance (12-tasks section 5) through the real command (marker ``db``)."""

import json
import re

import pytest

from tests.fakes.website_server import AUSTIN_SITES, DHAKA_SITES, Site
from tests.integration.e2e import exports
from tests.integration.e2e.fakes import fakes
from tests.integration.e2e.google import AUSTIN, DHAKA, CitySearch, city, refused
from tests.integration.e2e.scenario import E2e
from tests.integration.e2e.waiting import wait_until

pytestmark = pytest.mark.db

AUSTIN_ARGS = ("search", "coffee shop", "--city", "Austin", "--country", "US", "--yes")
FAST = ("--mode", "fast", "--profile", "full")
COUNT = "SELECT count(*) FROM business"
DUPLICATES = (
    "SELECT count(*) FROM (SELECT place_id FROM business GROUP BY place_id HAVING count(*)>1) d"
)


async def job_row(e2e: E2e) -> tuple[str, str, str | None]:
    row = (await e2e.db.rows("SELECT id, status, stop_reason FROM job"))[0]
    return str(row["id"])[:8], str(row["status"]), row["stop_reason"] and str(row["stop_reason"])


@pytest.mark.usefixtures("guard")
@pytest.mark.parametrize(
    ("template", "sites", "where"),
    [(AUSTIN, AUSTIN_SITES, ("Austin", "US")), (DHAKA, DHAKA_SITES, ("Dhaka", "BD"))],
)
async def test_search_exports_every_format(
    e2e: E2e, template: str, sites: tuple[Site, ...], where: tuple[str, str]
) -> None:
    async with fakes(e2e, sites, CitySearch(city(template, sites, 150), per_cell=40)):
        done = await e2e.run(
            "search",
            "coffee shop",
            "--city",
            where[0],
            "--country",
            where[1],
            "--yes",
            *FAST,
            "--out",
            "a.csv",
            timeout_s=300,
        )
        assert done.code == 0, done.text
        job, status, _ = await job_row(e2e)
        assert status == "completed"
        for name in ("b.xlsx", "c.json"):
            more = await e2e.run("export", "--job", job, "--out", name, "--profile", "full")
            assert more.code == 0, more.text
        listed = await e2e.run("jobs", "list")
        shown = await e2e.run("jobs", "show", job)
        assert listed.code == 0 and job in listed.out, listed.text
        assert shown.code == 0 and "completed" in shown.out, shown.text
        every = await e2e.run("export", "--all", "--out", "all.csv")
        assert every.code == 0, every.text
    rows = exports.csv_rows(e2e.tmp / "a.csv")
    ids = exports.column(rows, "place_id")
    assert len(rows) > 120, "07 section 18.1: more than 120 leads, past one cell's cap"
    assert len(set(ids)) == len(ids)
    assert await e2e.db.count(DUPLICATES) == 0
    assert len(exports.xlsx_rows(e2e.tmp / "b.xlsx")) == len(rows)
    assert (e2e.tmp / "c.json").stat().st_size > 0
    assert rows[0]["name"] not in done.out, "summary must not print scraped text"
    exported = [phone for phone in exports.column(rows, "phone") if phone]
    assert exported and all(re.fullmatch(r"\+\d{8,15}", v) for v in exported), exported[:3]
    # 12 section 5 item 3: phones have a line type, emails carry flags and MX results, and
    # every contact has a confidence and its sources.
    assert all(r["phone_type"] for r in rows if r["phone"]), "every phone needs a line type"
    contacts = [c for r in rows for c in json.loads(r["contacts"] or "[]")]
    assert contacts, "the fixture sites must yield contacts"
    assert all(0.0 <= c["confidence"] <= 1.0 and c["sources"] for c in contacts), contacts[:3]
    emails = [r for r in rows if r["email"]]
    assert emails, "the fixture sites must yield at least one email"
    assert all(r["email_flags"] for r in emails), emails[:1]
    verdicts = {r["email_verified"] for r in emails}
    assert verdicts <= {"true", "false", ""}, verdicts
    assert "true" in verdicts, f"MX results must reach the export: {verdicts}"
    assert all(0.0 <= float(r["email_confidence"]) <= 1.0 for r in emails), emails[:1]
    assert all(r["source"] for r in rows), "every lead records where it came from"
    assert all("mx_ok" in r["email_flags"] for r in emails if r["email_verified"] == "true")


@pytest.mark.usefixtures("guard")
@pytest.mark.parametrize("kind", ["429", "unusual_traffic"])
async def test_block_ends_partial_and_keeps_rows(e2e: E2e, kind: str) -> None:
    search = CitySearch(city(AUSTIN, AUSTIN_SITES, 150), per_cell=40, until=3, then=refused(kind))
    # Real cooldowns are minutes long; the behaviour under test is how the job ends.
    e2e.settings["LEADATLAS_BREAKER_COOLDOWN_S"] = '{"http_429": 1, "unusual_traffic": 1}'
    e2e.settings["LEADATLAS_BLOCK_RETRY_WAITS_S"] = "[0.5, 0.5]"
    async with fakes(e2e, AUSTIN_SITES, search):
        done = await e2e.run(
            *AUSTIN_ARGS, *FAST, "--enrich", "off", "--out", "a.csv", timeout_s=300
        )
    assert done.code == 2, done.text  # partial
    _, status, reason = await job_row(e2e)
    assert status == "partial" and reason == "blocked"
    assert await e2e.db.count(COUNT) > 0
    assert exports.csv_rows(e2e.tmp / "a.csv")


@pytest.mark.usefixtures("guard")
async def test_killed_search_resumes_without_duplicates(e2e: E2e) -> None:
    e2e.settings["LEADATLAS_GOOGLE_SEARCH_MIN_INTERVAL_S"] = "1"
    async with fakes(e2e, AUSTIN_SITES, CitySearch(city(AUSTIN, AUSTIN_SITES, 150), per_cell=40)):
        running = await e2e.start(
            e2e.product.command(*AUSTIN_ARGS, *FAST, "--enrich", "off", "--no-export")
        )
        await wait_until(
            lambda: e2e.db.count(COUNT), lambda n: n > 0, timeout_s=90, what="first rows"
        )
        await running.stop()
        job, status, _ = await job_row(e2e)
        assert status == "running"
        resumed = await e2e.run("jobs", "resume", job, "--out", "r.csv", timeout_s=300)
        assert resumed.code == 0, resumed.text
    assert (await job_row(e2e))[1] == "completed"
    assert await e2e.db.count(DUPLICATES) == 0
    ids = exports.column(exports.csv_rows(e2e.tmp / "r.csv"), "place_id")
    assert ids and len(set(ids)) == len(ids)


@pytest.mark.usefixtures("guard")
async def test_estimate_enrich_site_cancel_and_canary(e2e: E2e) -> None:
    search = CitySearch(city(AUSTIN, AUSTIN_SITES, 150), per_cell=40)
    async with fakes(e2e, AUSTIN_SITES, search) as fake:
        estimate = await e2e.run("estimate", "cafe", "--city", "Austin", "--country", "US")
        assert estimate.code == 0 and await e2e.db.count("SELECT count(*) FROM job") == 0
        assert fake.google.requests == []
        site = await e2e.run(
            "enrich-site", AUSTIN_SITES[0].url, "--name", AUSTIN_SITES[0].name, "--show-values"
        )
        assert site.code == 0 and "@" in site.out, site.text
        done = await e2e.run(*AUSTIN_ARGS, *FAST, "--enrich", "off", "--no-export", timeout_s=300)
        assert done.code == 0, done.text
        job, _, _ = await job_row(e2e)
        cancel = await e2e.run("jobs", "cancel", job)
        assert "nothing to cancel" in cancel.text, cancel.text
