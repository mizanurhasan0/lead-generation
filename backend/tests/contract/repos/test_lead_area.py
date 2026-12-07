"""BusinessRepo contract: ``LeadFilter.in_area`` with and without a job (05 §8, W2-3).

With ``job_id`` the filter reads that job's result. Without one it spans every job a lead is
linked to: ``True`` selects leads in area for at least one job, ``False`` leads that are linked
and in area for none; a lead with no job link at all matches neither.
"""

from dataclasses import dataclass

from leadatlas.domain import BusinessId, JobId, LeadFilter, PageRequest
from tests.contract.repos.builders import all_leads, ids_of, place, upsert
from tests.contract.repos.conftest import Harness
from tests.fakes.factories import make_job_spec


@dataclass(frozen=True, slots=True)
class AreaPopulation:
    """Two jobs and four leads: in area, in area for one job only, never in area, never linked."""

    first: JobId
    second: JobId
    inside: BusinessId
    mixed: BusinessId
    outside: BusinessId
    unlinked: BusinessId


async def area_population(h: Harness) -> AreaPopulation:
    """``inside`` is in area for the first job; ``mixed`` is out of area for the first job and in
    area for the second; ``outside`` is out of area for both; ``unlinked`` belongs to no job.
    """
    first = await h.repos.jobs.create(make_job_spec(), None)
    second = await h.repos.jobs.create(make_job_spec(name="Cafes in Dhaka"), None)
    leads: dict[str, BusinessId] = {}
    for key in ("inside", "mixed", "outside", "unlinked"):
        leads[key] = (await upsert(h, place(key.upper()))).business_id
    link = h.repos.jobs.link_result
    await link(first.id, leads["inside"], distance_m=1.0, in_area=True)
    await link(first.id, leads["mixed"], distance_m=2.0, in_area=False)
    await link(second.id, leads["mixed"], distance_m=3.0, in_area=True)
    await link(first.id, leads["outside"], distance_m=4.0, in_area=False)
    await link(second.id, leads["outside"], distance_m=5.0, in_area=False)
    return AreaPopulation(first.id, second.id, **leads)


async def test_in_area_without_a_job_spans_every_linked_job(harness: Harness) -> None:
    """A lead is in area when any linked job says so, and out of area only when it is linked and
    no job says so; the lead view itself stays job-less (no distance, no area flag)."""
    p = await area_population(harness)
    assert set(await ids_of(harness, LeadFilter(in_area=True))) == {p.inside, p.mixed}
    assert set(await ids_of(harness, LeadFilter(in_area=False))) == {p.outside}
    for lead in await all_leads(harness, LeadFilter(in_area=True)):
        assert (lead.in_area, lead.distance_m) == (None, None)
    page = await harness.repos.businesses.search(
        LeadFilter(in_area=False), PageRequest(limit=1, with_total=True)
    )
    assert (page.total, page.total_is_lower_bound) == (1, False)


async def test_in_area_with_a_job_reads_only_that_job(harness: Harness) -> None:
    """With ``job_id`` the rule is unchanged: only that job's result counts."""
    p = await area_population(harness)
    expected = {
        (p.first, True): {p.inside},
        (p.first, False): {p.mixed, p.outside},
        (p.second, True): {p.mixed},
        (p.second, False): {p.outside},
    }
    for (job_id, in_area), wanted in expected.items():
        found = set(await ids_of(harness, LeadFilter(job_id=job_id, in_area=in_area)))
        assert found == wanted
