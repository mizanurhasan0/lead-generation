"""GoogleDetailEnricher: strategies P and Q, identity check, merge, kill switch (02 §6)."""

import asyncio
import dataclasses

import pytest

from leadatlas.domain import (
    BlockKind,
    GeoPoint,
    ParseResult,
    Place,
    PlaceIds,
    PlaceSource,
    Settings,
    Weekday,
)
from leadatlas.maps.browser_manager import BrowserManager
from leadatlas.maps.detail import GoogleDetailEnricher
from leadatlas.maps.detail_rules import (
    choose_candidate,
    distance_m,
    same_place,
    wanted_fields,
)
from leadatlas.maps.kill_switch import Admission, KillSwitch
from leadatlas.maps.preview import PreviewPb
from leadatlas.maps.transport import TransportError
from leadatlas.maps.tuning import MapsTuning
from tests.fakes import FakeClock
from tests.fakes.google_server import SORRY_PATH, search_body, synth_records
from tests.unit.maps.collector_support import (
    PageScript,
    ParkedTransport,
    Rig,
    ScriptedTransport,
    http_reply,
    make_manager,
    make_rig,
)

NEEDED = frozenset({"phone_raw", "website_url", "hours"})
P_ON = MapsTuning(detail_preview_enabled=True)


def _listing(rig: Rig, n: int = 0, **update: object) -> Place:
    """A search record with phone, website and hours removed."""
    place = rig.deps.parser.parse_search(search_body(synth_records(1, start=n))).places[0]
    blank: dict[str, object] = {"phone_raw": None, "website_url": None, "hours": None}
    return place.model_copy(update={**blank, **update})


def _payload(n: int = 0) -> str:
    return search_body(synth_records(1, start=n))


def _enricher(
    rig: Rig, transport: ScriptedTransport, browsers: BrowserManager | None = None
) -> GoogleDetailEnricher:
    return GoogleDetailEnricher(rig.deps, transport, browsers)


async def test_detail_no_request_when_nothing_needed() -> None:
    rig = make_rig(P_ON)
    transport = ScriptedTransport()
    place = _listing(rig).model_copy(update={"phone_raw": "+1 512"})
    result = await _enricher(rig, transport).enrich(place, frozenset({"phone_raw", "rating"}))
    assert result.place == place
    assert result.filled == frozenset()
    assert transport.calls == []
    assert rig.clock.sleeps == []


async def test_detail_fills_only_missing_needed() -> None:
    rig = make_rig(P_ON)
    transport = ScriptedTransport().add(http_reply(200, _payload()))
    place = _listing(rig, phone_raw="+1 000")
    result = await _enricher(rig, transport).enrich(place, frozenset({"phone_raw", "website_url"}))
    assert result.filled == frozenset({"website_url"})
    assert result.place.phone_raw == "+1 000"
    assert result.place.website_url == "https://deardiary.coffee/"
    assert result.place.hours is None  # not needed
    assert result.place.source is PlaceSource.DETAIL_RPC
    url, params, _ = transport.calls[0]
    assert url == "https://www.google.com/maps/preview/place"
    assert params["hl"] == "en"
    assert 0.05 <= rig.clock.sleeps[0] <= 0.15


async def test_detail_preview_setting_switches_strategy_p_on() -> None:
    """Only the setting lets the enricher use strategy P; it is off by default."""
    rig = make_rig(MapsTuning.from_settings(Settings(maps_detail_preview_enabled=True)))
    transport = ScriptedTransport().add(http_reply(200, _payload()))
    enricher = GoogleDetailEnricher(rig.deps, transport, None)
    assert (await enricher.enrich(_listing(rig), NEEDED)).filled == NEEDED
    assert transport.calls[0][0].endswith("/maps/preview/place")
    off = make_rig(MapsTuning.from_settings(Settings(maps_detail_preview_enabled=False)))
    silent = ScriptedTransport()
    await GoogleDetailEnricher(off.deps, silent, None).enrich(_listing(off), NEEDED)
    assert silent.calls == []  # off and no browser: nothing is requested


async def test_detail_identity_mismatch_fills_nothing() -> None:
    rig = make_rig(P_ON)
    transport = ScriptedTransport().add(http_reply(200, _payload(n=7)))
    result = await _enricher(rig, transport).enrich(_listing(rig), NEEDED)
    assert result.filled == frozenset()
    assert result.warnings == ("detail:identity_mismatch",)


def test_detail_name_and_distance_corroboration() -> None:
    rig = make_rig()
    base = _listing(rig)
    bare_ids = base.ids.model_copy(update={"place_id": None, "cid": None, "data_id": None})
    no_ids = base.model_copy(update={"ids": bare_ids})
    near = base.model_copy(update={"ids": bare_ids, "name": "  fixture   PLACE 0 "})
    assert same_place(no_ids, near)
    assert base.location is not None
    far_point = GeoPoint(lat=base.location.lat + 0.0036, lng=base.location.lng)  # ~400 m
    far = near.model_copy(update={"location": far_point})
    assert distance_m(base.location, far_point) > 350
    assert not same_place(no_ids, far)
    assert not same_place(no_ids, near.model_copy(update={"name": "Other"}))
    assert same_place(no_ids, near.model_copy(update={"location": None}))


def test_shared_id_decides() -> None:
    rig = make_rig()
    a, b = _listing(rig, 0), _listing(rig, 1)
    assert not same_place(a, b)
    assert a.ids.data_id is not None
    shared = b.ids.model_copy(update={"data_id": a.ids.data_id.upper()})
    upper = b.model_copy(update={"ids": shared})
    assert same_place(a, upper)


async def test_detail_missing_optional_is_success() -> None:
    rig = make_rig(P_ON)
    records = synth_records(1, start=3)  # record 3 has no phone
    enricher = _enricher(rig, ScriptedTransport().add(http_reply(200, search_body(records))))
    result = await enricher.enrich(_listing(rig, 3), frozenset({"phone_raw"}))
    assert result.filled == frozenset()
    assert result.block is None
    assert enricher.kill_switch.failures == 0


async def test_detail_kill_switch_cycle() -> None:
    rig = make_rig(P_ON)
    transport = ScriptedTransport().add(*(http_reply(200, "<html>x</html>") for _ in range(3)))
    enricher = _enricher(rig, transport)
    place = _listing(rig)
    for _ in range(3):
        result = await enricher.enrich(place, NEEDED)
        assert result.warnings == ("detail:strategy_failed",)
        assert result.block is None
    assert enricher.kill_switch.is_open
    before = len(transport.calls)
    assert (await enricher.enrich(place, NEEDED)).filled == frozenset()
    assert len(transport.calls) == before  # no request while open (no Q without browsers)
    rig.clock.advance(121)
    transport.add(http_reply(200, "<html>x</html>"))
    await enricher.enrich(place, NEEDED)  # the single probe fails
    assert len(transport.calls) == before + 1
    rig.clock.advance(121)
    await enricher.enrich(place, NEEDED)
    assert len(transport.calls) == before + 1  # cooldown doubled to 240 s
    rig.clock.advance(120)
    transport.add(http_reply(200, _payload()))
    assert (await enricher.enrich(place, NEEDED)).filled
    assert not enricher.kill_switch.is_open


async def test_kill_switch_cooldown_capped() -> None:
    clock = FakeClock()
    switch = KillSwitch(clock, threshold=1, cooldown_s=600)
    await switch.failure(Admission(probe=False))
    for _ in range(3):
        clock.advance(2000)
        probe = await switch.allow()
        assert probe is not None and probe.probe
        assert not await switch.allow()  # one probe at a time
        await switch.failure(probe)
    clock.advance(959)
    assert not await switch.allow()
    clock.advance(2)
    assert await switch.allow()


async def test_detail_block_not_double_counted() -> None:
    rig = make_rig(P_ON)
    enricher = _enricher(rig, ScriptedTransport().add(http_reply(429)))
    result = await enricher.enrich(_listing(rig), NEEDED)
    assert result.block is not None and result.block.kind is BlockKind.HTTP_429
    assert result.block.target == "google.detail"
    assert enricher.kill_switch.failures == 0


async def _opened_switch(rig: Rig, transport: ScriptedTransport) -> GoogleDetailEnricher:
    """An enricher whose kill switch is open, with the cooldown just over."""
    transport.add(*(http_reply(200, "<html>x</html>") for _ in range(3)))
    enricher = _enricher(rig, transport)
    for _ in range(3):
        await enricher.enrich(_listing(rig), NEEDED)
    assert enricher.kill_switch.is_open
    rig.clock.advance(121)
    return enricher


async def test_detail_probe_cancelled_frees_the_probe_slot() -> None:
    """A probe call that is cancelled leaves no verdict: P may be probed again."""
    rig = make_rig(P_ON)
    transport = ParkedTransport()
    transport.release.set()
    enricher = await _opened_switch(rig, transport)
    place = _listing(rig)
    transport.release.clear()  # the parked probe never takes an answer off the script
    probe = asyncio.create_task(enricher.enrich(place, NEEDED))
    for _ in range(20):  # the probe is now parked inside its preview request
        await asyncio.sleep(0)
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe
    assert transport.arrived == 4  # the parked call is the probe: its request was sent
    transport.release.set()
    transport.add(http_reply(200, _payload()))
    assert (await enricher.enrich(place, NEEDED)).filled == NEEDED  # P was used again


async def test_detail_probe_error_frees_the_probe_slot() -> None:
    """Any exception but ``FormatChanged`` leaves no verdict on the probe either."""
    rig = make_rig(P_ON)
    transport = ScriptedTransport()
    enricher = await _opened_switch(rig, transport)
    place = _listing(rig)
    transport.add(RuntimeError("bug in transport"))
    with pytest.raises(RuntimeError, match="bug in transport"):
        await enricher.enrich(place, NEEDED)
    transport.add(http_reply(200, _payload()))
    assert (await enricher.enrich(place, NEEDED)).filled == NEEDED


# ---------------------------------------------------------------- ambiguous answers (02 §6.3)


class _CandidateParser:
    """A ``PlaceParser`` whose ``parse_place`` returns fixed candidate records."""

    def __init__(self, *candidates: Place) -> None:
        self._candidates = candidates

    def parse_search(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult:
        msg = f"parse_search({len(raw)} chars, source={source}): a detail lookup never searches"
        raise AssertionError(msg)

    def parse_place(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult:
        assert raw.startswith(")]}'")  # the enricher hands over the transport's body as it is
        if source is not None:
            stamped = tuple(p.model_copy(update={"source": source}) for p in self._candidates)
            return ParseResult(places=stamped, raw_count=len(stamped))
        return ParseResult(places=self._candidates, raw_count=len(self._candidates))


DETAIL_VALUES: dict[str, object] = {
    "phone_raw": "+1 512 555 0100",
    "website_url": "https://deardiary.coffee/",
    "hours": {Weekday.MONDAY: ("9-5",)},
}
"""What a detail answer knows about a place whose search record lacked all three."""


def _name_only_twin(listing: Place, *, metres: float) -> Place:
    """A record with no id type in common with ``listing``, named alike and ``metres`` away."""
    assert listing.location is not None
    moved = GeoPoint(lat=listing.location.lat + metres / 111_320, lng=listing.location.lng)
    return listing.model_copy(
        update={
            "ids": PlaceIds(place_id="ChIJtwin00000000000000000"),
            "location": moved,
            **DETAIL_VALUES,
        }
    )


def _listing_by_data_id(rig: Rig) -> Place:
    """A listing known by its ``data_id`` only (search records carry no ``place_id``)."""
    base = _listing(rig)
    return base.model_copy(update={"ids": PlaceIds(data_id=base.ids.data_id)})


def test_choose_candidate_rejects_an_ambiguous_name_only_pair() -> None:
    """Several records that are merely same-named and near: none is taken on faith."""
    listing = _listing_by_data_id(make_rig())
    twin = _name_only_twin(listing, metres=50)
    assert choose_candidate(listing, [twin]) is twin
    assert choose_candidate(listing, [twin, _name_only_twin(listing, metres=80)]) is None
    same = listing.model_copy(update={"ids": PlaceIds(data_id=listing.ids.data_id)})
    assert choose_candidate(listing, [twin, same]) is same  # a shared id is never ambiguous


async def test_several_name_only_candidates_fill_nothing() -> None:
    """The answer holds two records that could both be the place: nothing is filled."""
    rig = make_rig(P_ON)
    listing = _listing_by_data_id(rig)
    twins = _CandidateParser(
        _name_only_twin(listing, metres=50), _name_only_twin(listing, metres=80)
    )
    deps = dataclasses.replace(rig.deps, parser=twins)
    enricher = GoogleDetailEnricher(
        deps, ScriptedTransport().add(http_reply(200, _payload())), None
    )
    result = await enricher.enrich(listing, NEEDED)
    assert result.filled == frozenset()
    assert result.place == listing
    assert result.warnings == ("detail:ambiguous_candidates",)
    assert enricher.kill_switch.failures == 1  # an answer that identifies nothing is a failure


async def test_one_name_only_candidate_still_fills() -> None:
    """A single same-named record in range is the place (02 §6.3): the fields are taken."""
    rig = make_rig(P_ON)
    listing = _listing_by_data_id(rig)
    deps = dataclasses.replace(
        rig.deps, parser=_CandidateParser(_name_only_twin(listing, metres=50))
    )
    enricher = GoogleDetailEnricher(
        deps, ScriptedTransport().add(http_reply(200, _payload())), None
    )
    assert (await enricher.enrich(listing, NEEDED)).filled == NEEDED


async def test_detail_retries_transport_errors() -> None:
    rig = make_rig(P_ON)
    transport = ScriptedTransport().add(
        TransportError("timeout"), http_reply(503), http_reply(200, _payload())
    )
    result = await _enricher(rig, transport).enrich(_listing(rig), NEEDED)
    assert result.filled == NEEDED
    assert rig.limiter.count("google.detail") == 2


async def test_detail_without_strategies_returns_unchanged() -> None:
    rig = make_rig()
    transport = ScriptedTransport()
    place = _listing(rig)
    result = await _enricher(rig, transport).enrich(place, NEEDED)
    assert result.place == place
    assert transport.calls == []


async def test_detail_place_page_strategy() -> None:
    rig = make_rig()
    script = PageScript(states=[_payload()], probes=[{"consent_form": False, "controls": []}])
    manager, launcher = make_manager(rig, [script])
    result = await _enricher(rig, ScriptedTransport(), manager).enrich(_listing(rig), NEEDED)
    assert result.filled == NEEDED
    assert result.place.source is PlaceSource.PLACE_STATE
    page = launcher.browsers[0].contexts[1].pages[0]
    assert page.gotos[0].endswith("&hl=en")
    assert page.closed


async def test_detail_place_page_follows_the_configured_origin() -> None:
    """With another origin configured, a Google place link is opened there, never at Google."""
    rig = make_rig()
    script = PageScript(states=[_payload()], probes=[{"consent_form": False, "controls": []}])
    manager, launcher = make_manager(rig, [script])
    origin = "http://127.0.0.1:8765"
    enricher = GoogleDetailEnricher(rig.deps, ScriptedTransport(), manager, origin=origin)
    result = await enricher.enrich(_listing(rig), NEEDED)
    assert result.filled == NEEDED
    (goto,) = launcher.browsers[0].contexts[1].pages[0].gotos
    assert goto.startswith(f"{origin}/maps/place/")
    assert "google.com" not in goto


async def test_detail_place_page_block_and_failure() -> None:
    rig = make_rig()
    sorry = "https://www.google.com" + SORRY_PATH
    manager, _ = make_manager(rig, [PageScript(url_after_goto=sorry)])
    result = await _enricher(rig, ScriptedTransport(), manager).enrich(_listing(rig), NEEDED)
    assert result.block is not None and result.block.kind is BlockKind.UNUSUAL_TRAFFIC
    manager, _ = make_manager(rig, [PageScript(states=[None])])
    result = await _enricher(rig, ScriptedTransport(), manager).enrich(_listing(rig), NEEDED)
    assert result.warnings == ("detail:strategy_failed",)
    manager, _ = make_manager(rig, [PageScript(nav_timeouts=2)])
    result = await _enricher(rig, ScriptedTransport(), manager).enrich(_listing(rig), NEEDED)
    assert result.block is not None and result.block.kind is BlockKind.TIMEOUT


@pytest.mark.parametrize("body", [")]}'\n[1, 2", ")]}'\n[" + '"x",' * 40_000 + "null]"])
async def test_preview_format_problems_are_strategy_failures(body: str) -> None:
    rig = make_rig(P_ON)
    enricher = _enricher(rig, ScriptedTransport().add(http_reply(200, body)))
    result = await enricher.enrich(_listing(rig), NEEDED)
    assert result.warnings == ("detail:strategy_failed",)
    assert enricher.kill_switch.failures == 1


def test_wanted_fields_and_preview_pb() -> None:
    rig = make_rig()
    place = _listing(rig, hours={})
    assert wanted_fields(place, NEEDED | {"rating"}) == {"phone_raw", "website_url"}
    pb = PreviewPb("0x1:0x2", GeoPoint(lat=1.5, lng=2.5), "ChIJabcdefghijk").render()
    assert pb.startswith("!1m1!1s0x1:0x2!3m3!1d")
    assert pb.endswith("!2d2.5!3d1.5!19sChIJabcdefghijk")
    assert PreviewPb("0x1:0x2").render() == "!1m1!1s0x1:0x2"
