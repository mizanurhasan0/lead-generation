"""Detail, enrich and verification stages end to end (06 A4.6, A4.7, A5.3)."""

from datetime import timedelta

from leadatlas.domain import (
    BlockKind,
    BlockSignal,
    CheckOutcome,
    Cms,
    Contact,
    ContactFlag,
    ContactKind,
    EmailHost,
    EnrichMode,
    FetchStatus,
    JobStatus,
    StopReason,
    TechProfile,
    WebsiteProfile,
)
from tests.fakes import FakeDetailEnricher, FakeDomainVerifier, FakeSiteCrawler
from tests.fakes.factories import make_website_profile
from tests.integration.pipeline.fakes import ScriptCollector, clean, places_for
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import SimClock


async def test_hybrid_detail_only_missing(sim: SimClock) -> None:
    collector = ScriptCollector(sim)
    detail = FakeDetailEnricher({"pid:P-c0-1": {"phone_raw": "+880 1712 345678"}})
    h = Harness.build(sim, collector=collector, detail=detail)
    cell = (await h.initial_cells())[0]
    full = places_for(
        cell, 1, phone_raw="01700000001", website_url="https://full.example/", hours={}
    )
    no_phone = places_for(cell, 2, website_url="https://np.example/", hours={})[1:]
    bare = places_for(cell, 3)[2:]
    collector.script["c0"] = [clean(*full, *no_phone, *bare)]
    job = await h.run(spec(collect_mode="hybrid"))
    needed = {str(place.ids.place_id): fields for place, fields in detail.calls}
    assert needed == {
        "P-c0-1": frozenset({"phone_raw"}),
        "P-c0-2": frozenset({"phone_raw", "website_url", "hours"}),
    }
    assert job.progress.details_total == 2
    assert job.progress.details_done == 2
    assert job.status is JobStatus.COMPLETED
    leads = [lead for lead in h.store.businesses.values() if lead.place_id == "P-c0-1"]
    assert leads[0].phone_raw == "+880 1712 345678"
    rerun = await h.run(spec(collect_mode="hybrid"))  # checked recently: no new detail calls
    assert rerun.progress.details_total == 0


async def test_detail_block_stops_stage_only(sim: SimClock) -> None:
    block = BlockSignal(
        kind=BlockKind.HTTP_429, target="google.detail", detail=None, observed_at=sim.now()
    )
    detail = FakeDetailEnricher(block=block)
    collector = ScriptCollector(
        sim, default=lambda q: clean(*places_for(q.cell, 1, website_url="https://acme.example/"))
    )
    h = Harness.build(sim, collector=collector, detail=detail)
    job = await h.run(spec(collect_mode="hybrid", enrich_mode="key_pages"))
    assert len(detail.calls) == 3
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.BLOCKED
    assert len(h.crawler.calls) == 1
    assert len(h.store.scores) == 9
    assert all(b.detail_checked_at is None for b in h.store.businesses.values())


def profile(domain: str, **fields: object) -> WebsiteProfile:
    return make_website_profile(domain, **fields)


async def test_enrich_once_per_domain_and_cache(sim: SimClock) -> None:
    collector = ScriptCollector(sim)
    h = Harness.build(sim, collector=collector)
    old = sim.now() - timedelta(days=2)
    await h.deps.websites.save(profile("cached.example", crawled_at=sim.now()))
    await h.deps.websites.save(
        profile("failed.example", fetch_status=FetchStatus.DNS_ERROR, crawled_at=old)
    )
    await h.deps.websites.save(profile("shallow.example", enrich_mode=EnrichMode.HOMEPAGE))
    await h.deps.websites.save(profile("wrong.example", mismatch=True))
    cell = (await h.initial_cells())[0]
    domains = ["a", "a", "cached", "failed", "shallow", "wrong"]
    places = [
        places_for(cell, i + 1, website_url=f"https://{d}.example/")[i]
        for i, d in enumerate(domains)
    ]
    collector.script["c0"] = [clean(*places)]
    job = await h.run(spec(enrich_mode="key_pages"))
    crawled = sorted(call.website_url for call in h.crawler.calls)
    assert crawled == [
        "https://a.example/",
        "https://failed.example/",
        "https://shallow.example/",
        "https://wrong.example/",
    ]
    assert job.progress.websites_total == 5
    assert job.progress.websites_done == 5
    assert job.status is JobStatus.COMPLETED


def email(value: str) -> Contact:
    return Contact(
        kind=ContactKind.EMAIL,
        value=value,
        sources=("https://x.example/",),
        confidence=0.9,
        is_official=False,
    )


async def test_verify_once_per_mail_domain(sim: SimClock) -> None:
    ok = (CheckOutcome(succeeded=True, valid=True, exists=True, reason=None), EmailHost.OTHER)
    failed = (CheckOutcome(succeeded=False, valid=None, exists=None, reason="timeout"), None)
    verifier = FakeDomainVerifier({"a.example": ok, "shared.example": failed})
    crawler = FakeSiteCrawler(
        sim,
        {
            "https://a.example/": profile(
                "a.example", contacts=(email("info@a.example"), email("x@shared.example"))
            ),
            "https://b.example/": profile(
                "b.example",
                contacts=(email("y@shared.example"),),
                tech=TechProfile(cms=Cms.WORDPRESS, mobile_friendly=True, https=True),
            ),
        },
    )
    collector = ScriptCollector(sim)
    h = Harness.build(sim, collector=collector, verifier=verifier, crawler=crawler)
    cell = (await h.initial_cells())[0]
    places = [
        places_for(cell, 2, website_url="https://a.example/")[0],
        places_for(cell, 2, website_url="https://b.example/")[1],
    ]
    collector.script["c0"] = [clean(*places)]
    await h.run(spec(enrich_mode="key_pages", detect_tech=False))
    assert sorted(verifier.checked) == ["a.example", "shared.example"]
    saved_a = await h.deps.websites.get_fresh("a.example", 3600)
    saved_b = await h.deps.websites.get_fresh("b.example", 3600)
    assert saved_a is not None
    assert saved_b is not None
    flags = {c.value: c.flags for c in saved_a.contacts}
    assert ContactFlag.MX_OK in flags["info@a.example"]
    assert not flags["x@shared.example"] & {ContactFlag.MX_OK, ContactFlag.MX_FAIL}
    assert saved_b.tech is None  # detect_tech=False never writes tech


async def test_verify_off_skips_verifier(sim: SimClock) -> None:
    crawler = FakeSiteCrawler(
        sim, {"https://a.example/": profile("a.example", contacts=(email("i@a.example"),))}
    )
    collector = ScriptCollector(
        sim, default=lambda q: clean(*places_for(q.cell, 1, website_url="https://a.example/"))
    )
    h = Harness.build(sim, collector=collector, crawler=crawler)
    await h.run(spec(enrich_mode="key_pages", verify_emails=False))
    assert h.verifier.checked == []
    assert len(crawler.calls) == 1
