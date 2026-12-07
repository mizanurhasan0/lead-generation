"""BusinessRepo contract: filters, keyset pages, signed cursors, totals, stream (05 §8)."""

import base64
from typing import Any

import pytest

from leadatlas.domain import (
    BBox,
    BusinessId,
    Cms,
    ContactFlag,
    InvalidInput,
    LeadFilter,
    LeadScore,
    LeadSort,
    PageRequest,
    Pixel,
    TechProfile,
    WebsiteKind,
)
from tests.contract.repos.builders import (
    all_leads,
    crawl,
    email,
    ids_of,
    later,
    located,
    phone,
    place,
    social,
    upsert,
)
from tests.contract.repos.conftest import Harness
from tests.fakes.factories import make_job_spec

N_LEADS = 30


async def _population(h: Harness) -> list[BusinessId]:
    """30 businesses with ties and unknown values in every sort key."""
    ids = []
    for i in range(N_LEADS):
        fields: dict[str, Any] = {
            "name": f"Shop {i % 7}",
            "rating": None if i % 5 == 0 else float(i % 4),
            "review_count": None if i % 6 == 0 else i % 3,
        }
        r = await upsert(h, place(f"P{i:02d}", at=later(i % 4), **fields))
        ids.append(r.business_id)
    scored = [
        (b, LeadScore(total=(n * 13) % 5 * 20, profile="default", parts=()))
        for n, b in enumerate(ids)
        if n % 3
    ]
    await h.repos.scores.save_many(scored)
    return ids


@pytest.mark.parametrize("sort", list(LeadSort))
@pytest.mark.parametrize("descending", [None, True, False])
async def test_keyset_walk_all_sorts(
    harness: Harness, sort: LeadSort, descending: bool | None
) -> None:
    ids = await _population(harness)
    job_id = None
    if sort is LeadSort.DISTANCE:
        job = await harness.repos.jobs.create(make_job_spec(), None)
        job_id = job.id
        for n, b in enumerate(ids):
            distance = None if n % 4 == 0 else float(n % 5)
            await harness.repos.jobs.link_result(job.id, b, distance_m=distance, in_area=True)
    flt = LeadFilter(job_id=job_id, sort=sort, descending=descending)
    walked: list[BusinessId] = []
    cursor = None
    while True:
        page = await harness.repos.businesses.search(flt, PageRequest(limit=7, cursor=cursor))
        walked += [lead.business_id for lead in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert sorted(walked) == sorted(ids)
    assert walked == [lead.business_id for lead in await all_leads(harness, flt)]


async def test_keyset_stable_under_writes(harness: Harness) -> None:
    ids = await _population(harness)
    flt = LeadFilter(sort=LeadSort.NAME)
    page = await harness.repos.businesses.search(flt, PageRequest(limit=10))
    seen = [lead.business_id for lead in page.items]
    for i in range(5):
        await upsert(harness, place(f"NEW{i}", name="Aaa first"))
        await upsert(harness, place(f"NEWZ{i}", name="Zzz last"))
    cursor = page.next_cursor
    while cursor is not None:
        page = await harness.repos.businesses.search(flt, PageRequest(limit=10, cursor=cursor))
        seen += [lead.business_id for lead in page.items]
        cursor = page.next_cursor
    untouched = [b for b in seen if b in ids]
    assert sorted(untouched) == sorted(ids)
    assert len(seen) == len(set(seen))


async def test_cursor_tamper_rejected(harness: Harness) -> None:
    await _population(harness)
    flt = LeadFilter(sort=LeadSort.RATING)
    page = await harness.repos.businesses.search(flt, PageRequest(limit=5))
    token = page.next_cursor
    assert token is not None
    body, mac = token.split(".")
    payload = base64.urlsafe_b64decode(body + "==").replace(b'"rating"', b'"name"')
    forged = base64.urlsafe_b64encode(payload).rstrip(b"=").decode() + "." + mac
    bad = [forged, body + "." + mac[::-1], token + "x", "x" * 2000, "not-a-token"]
    for candidate in bad:
        with pytest.raises(InvalidInput, match="invalid cursor"):
            await harness.repos.businesses.search(flt, PageRequest(cursor=candidate))
    other_requests = [
        LeadFilter(sort=LeadSort.NAME),
        LeadFilter(sort=LeadSort.RATING, descending=False),
        LeadFilter(sort=LeadSort.RATING, min_rating=1.0),
    ]
    for other in other_requests:
        with pytest.raises(InvalidInput):
            await harness.repos.businesses.search(other, PageRequest(cursor=token))
    jobs_page = PageRequest(cursor=token)
    with pytest.raises(InvalidInput):
        await harness.repos.jobs.list(jobs_page)


async def test_totals(harness: Harness) -> None:
    await _population(harness)
    first = await harness.repos.businesses.search(
        LeadFilter(), PageRequest(limit=5, with_total=True)
    )
    assert (first.total, first.total_is_lower_bound) == (N_LEADS, False)
    assert first.next_cursor is not None
    nxt = PageRequest(limit=5, cursor=first.next_cursor, with_total=True)
    assert (await harness.repos.businesses.search(LeadFilter(), nxt)).total is None


async def test_scores_on_leads(harness: Harness) -> None:
    r = await upsert(harness, place("P1"))
    await harness.repos.scores.save_many(
        [(r.business_id, LeadScore(total=70, profile="default", parts=()))]
    )
    await harness.repos.scores.save_many(
        [(r.business_id, LeadScore(total=80, profile="default", parts=()))]
    )
    await harness.repos.scores.save_many(
        [(r.business_id, LeadScore(total=10, profile="other", parts=()))]
    )
    lead = await harness.repos.businesses.get(r.business_id)
    assert lead is not None
    assert lead.score is not None
    assert lead.score.total == 80
    assert await ids_of(harness, LeadFilter(min_score=80)) == [r.business_id]
    assert await ids_of(harness, LeadFilter(min_score=81)) == []
    other = await ids_of(harness, LeadFilter(min_score=10, score_profile="other"))
    assert other == [r.business_id]


async def _filter_population(h: Harness) -> dict[str, BusinessId]:
    tech = TechProfile(cms=Cms.WORDPRESS, pixels=frozenset({Pixel.META}))
    await h.repos.websites.save(
        crawl(
            email("info@site.example", ContactFlag.MX_OK),
            social("https://fb.com/site"),
            domain="site.example",
            tech=tech,
        )
    )
    rich = located(
        "RICH",
        name="Dhaka Dental Care",
        rating=4.8,
        review_count=120,
        categories=("Dentist", "Clinic"),
        address={"full": "Road 7, Dhanmondi", "city": "Dhaka", "country_code": "BD"},
        website_url="https://site.example/",
    )
    a = await upsert(h, rich, WebsiteKind.SITE, "site.example", phone())
    bare = place("BARE", name="Corner Shop", at=later(100))
    b = await upsert(h, bare)
    fb = place("FB", name="Social Cafe", website_url="https://facebook.com/cafe")
    c = await upsert(h, fb, WebsiteKind.SOCIAL_ONLY)
    return {"rich": a.business_id, "bare": b.business_id, "social": c.business_id}


FILTER_CASES: list[tuple[dict[str, object], set[str]]] = [
    ({"q": "dental"}, {"rich"}),
    ({"q": "dhanmondi"}, {"rich"}),
    ({"q": "50%_off"}, set()),
    ({"country": "BD"}, {"rich"}),
    ({"city": "DHAKA"}, {"rich"}),
    ({"category": "clinic"}, {"rich"}),
    ({"has_email": True}, {"rich"}),
    ({"has_email": False}, {"bare", "social"}),
    ({"has_verified_email": True}, {"rich"}),
    ({"has_verified_email": False}, {"bare", "social"}),
    ({"has_phone": True}, {"rich"}),
    ({"has_phone": False}, {"bare", "social"}),
    ({"phone_line_type": frozenset({"mobile"})}, {"rich"}),
    ({"has_website": True}, {"rich"}),
    ({"has_website": False}, {"bare", "social"}),
    ({"website_kind": frozenset({"social_only", "none"})}, {"bare", "social"}),
    ({"has_social": True}, {"rich", "social"}),
    ({"has_social": False}, {"bare"}),
    ({"min_rating": 4.5}, {"rich"}),
    ({"min_reviews": 0}, {"rich"}),
    ({"has_pixels": True}, {"rich"}),
    ({"has_pixels": False}, {"bare", "social"}),
    ({"pixels": frozenset({"meta"})}, {"rich"}),
    ({"pixels": frozenset({"tiktok"})}, set()),
    ({"cms": frozenset({"wordpress"})}, {"rich"}),
    ({"bbox": BBox(min_lat=23.0, min_lng=90.0, max_lat=24.0, max_lng=91.0)}, {"rich"}),
    ({"seen_after": later(50)}, {"bare"}),
    # Nobody in this population is linked to a job: an unlinked lead is in area for no job, and
    # it is not "out of area" either (unknown is never a negative).
    ({"in_area": True}, set()),
    ({"in_area": False}, set()),
]


@pytest.mark.parametrize(("fields", "expected"), FILTER_CASES)
async def test_lead_filters(
    harness: Harness, fields: dict[str, object], expected: set[str]
) -> None:
    names = await _filter_population(harness)
    found = set(await ids_of(harness, LeadFilter.model_validate(fields)))
    assert found == {names[n] for n in expected}


async def test_lead_carries_website_and_contacts(harness: Harness) -> None:
    names = await _filter_population(harness)
    lead = await harness.repos.businesses.get(names["rich"])
    assert lead is not None
    assert lead.website is not None
    assert [c.value for c in lead.website.contacts] == ["info@site.example", "https://fb.com/site"]
    assert lead.website.tech is not None
    assert lead.phone == phone()
    job = await harness.repos.jobs.create(make_job_spec(), None)
    await harness.repos.jobs.link_result(job.id, names["rich"], distance_m=12.5, in_area=False)
    in_job = await all_leads(harness, LeadFilter(job_id=job.id))
    assert [(x.distance_m, x.in_area) for x in in_job] == [(12.5, False)]
    assert await all_leads(harness, LeadFilter(job_id=job.id, in_area=True)) == []
