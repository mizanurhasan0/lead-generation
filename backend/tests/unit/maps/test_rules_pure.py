"""Pure rules: saturation, limited view, URLs, tuning, scroll state (02 §3.4, §4, §9, §15)."""

from datetime import timedelta

import pytest

from leadatlas.domain import GeoPoint, Place, Settings, Weekday
from leadatlas.maps.limited_view import LimitedView, detect_limited_view
from leadatlas.maps.page_reader import FeedMetrics, parse_metrics
from leadatlas.maps.saturation import StopCause, is_saturated, saturation
from leadatlas.maps.scroll import ScrollAnomaly, ScrollState
from leadatlas.maps.tuning import MapsTuning
from leadatlas.maps.urls import (
    fast_search_params,
    is_consent_host,
    is_place_url,
    is_search_page,
    is_search_response,
    maps_search_url,
    parse_place_href,
    with_language,
)
from tests.fakes import FakeClock
from tests.fakes.factories import make_place
from tests.unit.maps.collector_support import CENTER, make_cell, make_query

# ---------------------------------------------------------------- saturation


@pytest.mark.parametrize(
    ("unique", "cause", "expected"),
    [
        (200, StopCause.PAGE_CAP, True),
        (20, StopCause.PAGE_CAP, True),
        (145, StopCause.SHORT_PAGE, True),
        (99, StopCause.SHORT_PAGE, False),
        (100, StopCause.EMPTY_PAGE, True),
        (100, StopCause.NO_NEW, True),
        (100, StopCause.END_MARKER, True),
        (100, StopCause.UNCHANGED, True),
        (50, StopCause.TIME_CAP, True),
        (49, StopCause.ITERATION_CAP, False),
    ],
)
def test_saturation_rule(unique: int, cause: StopCause, expected: bool) -> None:
    assert is_saturated(unique=unique, in_cell=1, cause=cause, threshold=100, min_in_cell=1) is (
        expected
    )


@pytest.mark.parametrize(
    "cause",
    [
        StopCause.BLOCK,
        StopCause.MAX_RESULTS,
        StopCause.CANCELLED,
        StopCause.SINGLE_PLACE,
        StopCause.BUDGET,
    ],
)
def test_saturation_never_on_block_or_budget(cause: StopCause) -> None:
    assert not is_saturated(unique=200, in_cell=200, cause=cause, threshold=100, min_in_cell=1)


def test_collect_budget_is_reported_as_incomplete() -> None:
    cell = make_cell()
    places = tuple(make_place(name=f"P{i}", location=CENTER) for i in range(60))
    saturated, warnings = saturation(cell, places, StopCause.BUDGET, threshold=100, min_in_cell=1)
    assert not saturated
    assert warnings == ("incomplete:collect_budget",)


def test_saturation_needs_a_place_inside_the_cell() -> None:
    assert not is_saturated(
        unique=200, in_cell=0, cause=StopCause.PAGE_CAP, threshold=100, min_in_cell=1
    )


def test_saturation_warnings() -> None:
    cell = make_cell()
    outside = tuple(make_place(name=f"P{i}", location=GeoPoint(lat=1.0, lng=1.0)) for i in range(3))
    saturated, warnings = saturation(cell, outside, StopCause.PAGE_CAP, threshold=2, min_in_cell=1)
    assert not saturated
    assert warnings == ("saturation_suppressed:outside_cell",)
    _, warnings = saturation(cell, outside, StopCause.TIME_CAP, threshold=100, min_in_cell=1)
    assert warnings == ("incomplete:scroll_cap",)


# ---------------------------------------------------------------- limited view


def _batch(n: int, **fields: object) -> list[Place]:
    return [make_place("ChIJtest", **{"name": f"P{i}", **fields}) for i in range(n)]


def test_limited_view_detected() -> None:
    places = _batch(10, rating=4.5, review_count=None)
    assert detect_limited_view(places, min_batch=10) is LimitedView.LIMITED


def test_limited_view_small_batch_no_verdict() -> None:
    places = _batch(9, rating=4.5, review_count=None)
    assert detect_limited_view(places, min_batch=10) is None


def test_limited_view_suspected_and_clean() -> None:
    bare = _batch(10, rating=None, review_count=None)
    assert detect_limited_view(bare, min_batch=10) is LimitedView.SUSPECTED
    one_day = _batch(10, rating=4.0, review_count=3, hours={Weekday.MONDAY: ("9-5",)})
    assert detect_limited_view(one_day, min_batch=10) is LimitedView.SUSPECTED
    clean = _batch(10, rating=4.0, review_count=0)
    assert detect_limited_view(clean, min_batch=10) is None


# ---------------------------------------------------------------- urls


def test_search_url_format() -> None:
    query = make_query(keyword="coffee & tea/bar", country_code="US")
    url = maps_search_url(query, language="en")
    assert url == (
        "https://www.google.com/maps/search/coffee%20%26%20tea%2Fbar/"
        "@30.2672000,-97.7431000,14z?hl=en&gl=us"
    )
    assert maps_search_url(make_query(), language="en").endswith("14z?hl=en")


def test_fast_params_omit_gl_without_country() -> None:
    params = fast_search_params("x", pb="!1", language="en", country_code=None)
    assert "gl" not in params
    assert list(params) == ["tbm", "authuser", "hl", "q", "pb"]


def test_with_language_replaces_hl() -> None:
    url = with_language("https://www.google.com/maps/place/x?hl=de&a=1#frag", "en")
    assert url == "https://www.google.com/maps/place/x?a=1&hl=en"


def test_url_predicates() -> None:
    assert is_search_response("https://www.google.com/search?tbm=map&q=x")
    assert is_search_response("https://maps.google.com/search?q=x&tbm=map")
    assert not is_search_response("https://www.google.com/search?q=x")
    assert not is_search_response("https://evil.example/search?tbm=map")
    assert is_consent_host("https://consent.google.de/ml")
    assert is_consent_host("https://consent.youtube.com/m")
    assert not is_consent_host("https://consent.example.com/")
    assert not is_consent_host("https://www.google.com/")
    assert is_place_url("https://www.google.com/maps/place/Cafe/@1,2,3z")
    assert is_search_page("https://www.google.com/maps/search/cafe/@1,2,3z")


def test_parse_place_href() -> None:
    href = (
        "https://www.google.com/maps/place/Dear+Diary/data=!4m7!3m6"
        "!1s0x8644B5B055CD46FD:0x90bd2653f9c3ab4d!8m2!3d30.2743717!4d-97.7201973"
        "!16s%2Fg%2F11j1ssgp4h!19sChIJ_UbNVbC1RIYRTavD-VMmvZA?entry=ttu"
    )
    parsed = parse_place_href(href)
    assert parsed.data_id == "0x8644b5b055cd46fd:0x90bd2653f9c3ab4d"
    assert (parsed.lat, parsed.lng) == (30.2743717, -97.7201973)
    assert parsed.feature_id == "%2Fg%2F11j1ssgp4h"
    assert parsed.place_id == "ChIJ_UbNVbC1RIYRTavD-VMmvZA"


@pytest.mark.parametrize(
    "href",
    [
        "https://www.google.com/maps/search/x",
        "https://www.google.com/maps/place/x/data=!3d95.0!4d10.0",
        "https://www.google.com/maps/place/" + "!" * 5000,
    ],
)
def test_parse_place_href_malformed(href: str) -> None:
    parsed = parse_place_href(href)
    assert (parsed.data_id, parsed.lat, parsed.lng, parsed.place_id) == (None, None, None, None)


# ---------------------------------------------------------------- tuning


def test_tuning_defaults_match_settings() -> None:
    assert MapsTuning.from_settings(Settings()) == MapsTuning()


def test_tuning_reads_every_setting() -> None:
    settings = Settings(
        maps_fast_user_agent="UA", maps_browser_mode="headed", fast_max_pages=3,
        google_search_concurrency=2, maps_scroll_data_source="links",
    )  # fmt: skip
    tuning = MapsTuning.from_settings(settings)
    assert tuning.fast_user_agent == "UA"
    assert tuning.browser_mode == "headed"
    assert tuning.fast_max_pages == 3
    assert tuning.search_concurrency == 2
    assert tuning.scroll_data_source == "links"
    assert not tuning.detail_preview_enabled


def test_detail_preview_setting_reaches_the_tuning(monkeypatch: pytest.MonkeyPatch) -> None:
    """``maps_detail_preview_enabled`` is off by default (strategy P is UNVERIFIED) and is read
    from ``Settings`` like every other setting."""
    name = "LEADATLAS_MAPS_DETAIL_PREVIEW_ENABLED"
    monkeypatch.delenv(name, raising=False)
    assert Settings().maps_detail_preview_enabled is False
    assert MapsTuning.from_settings(Settings()).detail_preview_enabled is False
    monkeypatch.setenv(name, "true")
    assert Settings().maps_detail_preview_enabled is True
    assert MapsTuning.from_settings(Settings()).detail_preview_enabled is True


# ---------------------------------------------------------------- scroll state


def _state(tuning: MapsTuning | None = None) -> tuple[ScrollState, FakeClock]:
    clock = FakeClock()
    state = ScrollState(tuning or MapsTuning(), clock.now() + timedelta(seconds=300))
    return state, clock


def _m(height: int, cards: int, *, end: bool = False) -> FeedMetrics:
    return FeedMetrics(True, height, cards, end, "https://www.google.com/maps/search/x")


def test_scroll_stops_on_end_marker() -> None:
    state, _ = _state()
    outcomes = [state.after(_m(100 * i, 10 * i, end=i == 4)) for i in range(1, 5)]
    assert outcomes == [None, None, None, StopCause.END_MARKER]


def test_scroll_stops_on_unchanged_height() -> None:
    state, _ = _state()
    assert state.after(_m(100, 10)) is None
    assert state.after(_m(100, 10)) is None
    assert state.after(_m(100, 10)) is None  # two unchanged readings do not stop
    assert state.after(_m(100, 10)) is StopCause.UNCHANGED


def test_scroll_backoff_grows_and_resets() -> None:
    state, _ = _state()
    assert [state.take_backoff() for _ in range(4)] == [0.5, 0.75, 1.125, 1.6875]
    assert state.take_backoff() == 2.0
    state.after(_m(1, 1))
    assert state.take_backoff() == 0.5


def test_scroll_stops_on_time_cap() -> None:
    state, clock = _state()
    assert state.before(clock.now()) is None
    clock.advance(60)
    assert state.before(clock.now()) is StopCause.TIME_CAP


def test_scroll_stops_on_budget() -> None:
    state, clock = _state(MapsTuning(scroll_time_cap_s=1000.0))
    clock.advance(301)
    assert state.before(clock.now()) is StopCause.BUDGET


def test_scroll_stops_on_iteration_cap() -> None:
    state, clock = _state()
    for i in range(40):
        assert state.before(clock.now()) is None
        state.after(_m(i + 1, i + 1))
    assert state.before(clock.now()) is StopCause.ITERATION_CAP


def test_feed_without_cards_is_anomaly() -> None:
    state, _ = _state()
    assert state.after(_m(10, 0)) is None
    assert state.after(_m(20, 0)) is None
    assert state.after(_m(30, 0)) is ScrollAnomaly.FEED_WITHOUT_CARDS


def test_feed_without_cards_needs_a_feed_that_never_had_cards() -> None:
    """A reading without a feed is a failed read; a feed that showed cards is not without cards."""
    gone = FeedMetrics(False, 0, 0, False, "https://www.google.com/maps/search/x")
    state, _ = _state()
    assert [state.after(gone) for _ in range(3)] == [None, None, None]
    state, _ = _state()
    state.after(_m(100, 20))
    state.after(_m(100, 0))
    assert state.after(_m(100, 0)) is None
    deadline = FakeClock().now() + timedelta(seconds=300)
    seen = ScrollState(MapsTuning(), deadline, cards_seen=True)
    assert [seen.after(_m(10, 0)) for _ in range(4)] == [None, None, None, StopCause.UNCHANGED]


def test_no_new_batches() -> None:
    state, _ = _state()
    assert state.batches([20, 1]) is None
    assert state.batches([0]) is None
    assert state.batches([1]) is StopCause.NO_NEW
    state, _ = _state()
    assert state.batches([1, 1, 5, 1]) is None


def test_parse_metrics_defensive() -> None:
    assert parse_metrics(None, "u") == FeedMetrics(False, 0, 0, False, "u")
    raw = {"feed": True, "height": "x", "cards": 3, "end_marker": 1, "url": 5}
    assert parse_metrics(raw, "u") == FeedMetrics(True, 0, 3, False, "u")
