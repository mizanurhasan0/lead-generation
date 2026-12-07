"""``LeadFilter.in_area`` without a job on PostgreSQL: keyset pages, totals, stream (W2-3).

The rule itself is checked against both implementations by the repository contract suite
(``tests/contract/repos/test_lead_area.py``); this module runs it against the real server with
more rows than one page, in several sort orders.
"""

import pytest

from leadatlas.domain import BusinessId, JobId, LeadFilter, LeadSort, PageRequest, WebsiteKind
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import Repositories, build_repositories
from tests.contract.repos.builders import place
from tests.fakes import FakeClock, FakeRng
from tests.fakes.factories import make_job_spec
from tests.integration.db.pg import make_settings

pytestmark = pytest.mark.db

N_LEADS = 120
PAGE = 7
SORTS = (LeadSort.LAST_SEEN, LeadSort.NAME, LeadSort.REVIEW_COUNT)


def _repos(db: Database, clock: FakeClock) -> Repositories:
    return build_repositories(db, make_settings(), clock, FakeRng())


async def _populate(repos: Repositories) -> dict[str, JobId]:
    """Three equal groups: in area, in area for the second job only, never in area."""
    first = await repos.jobs.create(make_job_spec(), None)
    second = await repos.jobs.create(make_job_spec(name="Cafes in Dhaka"), None)
    for i in range(N_LEADS):
        business = await repos.businesses.upsert(place(f"P{i:03d}"), None, WebsiteKind.NONE)
        inside, mixed = i % 3 == 0, i % 3 == 1
        await repos.jobs.link_result(
            first.id, business.business_id, distance_m=float(i), in_area=inside
        )
        if mixed or not inside:
            await repos.jobs.link_result(
                second.id, business.business_id, distance_m=float(i), in_area=mixed
            )
    return {"first": first.id, "second": second.id}


@pytest.mark.parametrize(
    ("in_area", "expected_n"), [(True, 2 * N_LEADS // 3), (False, N_LEADS // 3)]
)
@pytest.mark.parametrize("sort", SORTS)
async def test_in_area_without_a_job_pages_counts_and_streams(
    db: Database, clock: FakeClock, in_area: bool, expected_n: int, sort: LeadSort
) -> None:
    repos = _repos(db, clock)
    await _populate(repos)
    flt = LeadFilter(in_area=in_area, sort=sort)
    walked: list[BusinessId] = []
    cursor = None
    while True:
        page = await repos.businesses.search(
            flt, PageRequest(limit=PAGE, cursor=cursor, with_total=cursor is None)
        )
        if cursor is None:
            assert (page.total, page.total_is_lower_bound) == (expected_n, False)
        walked += [lead.business_id for lead in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert len(walked) == len(set(walked)) == expected_n
    streamed = [lead async for lead in repos.businesses.stream(flt)]
    assert sorted(lead.business_id for lead in streamed) == sorted(walked)
    assert all((lead.in_area, lead.distance_m) == (None, None) for lead in streamed)
