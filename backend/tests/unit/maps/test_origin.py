"""What follows the configured Google origin (``maps_google_origin``) inside ``maps``.

The default is the real Google. With another origin, as the offline end-to-end tests use it,
requests, captured search responses and place pages all stay on that origin: a link that names
Google is opened on the configured origin instead.
"""

import pytest

from leadatlas.maps.transport_page import InPageTransport, build_fast_transport
from leadatlas.maps.tuning import MapsTuning
from leadatlas.maps.urls import GOOGLE_ORIGIN, is_search_response, on_origin
from tests.fakes import FakeClock
from tests.unit.maps.collector_support import PageScript, make_manager, make_rig

FAKE = "http://127.0.0.1:8765"
SEARCH = f"{FAKE}/search?tbm=map&authuser=0&hl=en&q=coffee"
LINK = "https://www.google.com/maps/place/X/@1.5,2.5,17z/data=!4m2!3m1!1s0xabc:0xdef"


def test_default_origin_is_the_real_google() -> None:
    assert GOOGLE_ORIGIN == "https://www.google.com"


@pytest.mark.parametrize(
    "url",
    ["https://www.google.com/search?tbm=map&q=x", "https://maps.google.com/search?q=x&tbm=map"],
)
def test_google_search_responses_are_recognised_by_default(url: str) -> None:
    assert is_search_response(url)
    assert not is_search_response(url, origin=FAKE)  # another origin is exclusive


def test_search_responses_are_recognised_on_the_configured_origin() -> None:
    assert is_search_response(SEARCH, origin=FAKE)
    assert not is_search_response(SEARCH)  # the default origin does not know it
    assert not is_search_response(f"{FAKE}/search?q=x", origin=FAKE)  # still a tbm=map request


def test_place_links_follow_the_configured_origin() -> None:
    assert on_origin(LINK, GOOGLE_ORIGIN) == LINK  # the default changes nothing
    path = "/maps/place/X/@1.5,2.5,17z/data=!4m2!3m1!1s0xabc:0xdef"
    assert on_origin(LINK, FAKE) == FAKE + path
    other = "https://example.org/maps/place/Y/data=x"
    assert on_origin(other, FAKE) == other  # not a Google link: left alone
    assert on_origin(FAKE + "/maps/place/Z", FAKE) == FAKE + "/maps/place/Z"


def test_in_page_transport_is_homed_on_the_configured_origin() -> None:
    rig = make_rig()
    manager, _ = make_manager(rig, [PageScript()])
    transport = build_fast_transport(
        MapsTuning(fast_transport="in_page"), manager, FakeClock(), origin=FAKE
    )
    assert isinstance(transport, InPageTransport)
    assert transport._home == f"{FAKE}/maps?hl=en"
