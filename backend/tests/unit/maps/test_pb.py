"""The fast-search ``pb`` builder (02 §3.1, spike S1)."""

import re
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from leadatlas.domain import GeoPoint
from leadatlas.maps.pb import SearchPb, camera_distance_m

AUSTIN = GeoPoint(lat=30.2672, lng=-97.7431)
DHAKA = GeoPoint(lat=23.7806, lng=90.4074)
TOKEN = re.compile(r"^(\d+)([a-zA-Z])(.*)$")


def tokens(pb: str) -> list[tuple[int, str, str]]:
    out = []
    for raw in pb.split("!")[1:]:
        match = TOKEN.match(raw)
        assert match is not None, raw
        out.append((int(match.group(1)), match.group(2), match.group(3)))
    return out


def assert_well_formed(pb: str) -> None:
    """Every ``m<n>`` message holds exactly the tokens that follow it (nesting is consistent)."""
    toks = tokens(pb)

    def consume(start: int, count: int) -> int:
        pos, used = start, 0
        while used < count:
            assert pos < len(toks)
            _, kind, value = toks[pos]
            pos += 1
            used += 1
            if kind == "m":
                end = consume(pos, int(value))
                used += end - pos
                pos = end
        return pos

    assert consume(0, len(toks)) == len(toks)


def test_pb_builder_fields() -> None:
    pb = SearchPb(center=AUSTIN, zoom=14, page_size=20, offset=40).render()
    assert pb.startswith(
        "!4m8!1m3!1d27567.54547138515!2d-97.7431!3d30.2672!3m2!1i1024!2i768!4f13.1!7i20!8i40!10b1"
    )
    assert pb.endswith("!77b1")
    assert "!24m108!" in pb
    assert "!34m19!" in pb
    assert_well_formed(pb)


def test_pb_omits_offset_on_first_page() -> None:
    pb = SearchPb(center=AUSTIN, zoom=14, page_size=20, offset=0).render()
    assert "!7i20!10b1" in pb
    assert "!8i" not in pb


def test_pb_has_no_session_blocks() -> None:
    pb = SearchPb(center=DHAKA, zoom=14, page_size=20, offset=20).render()
    fields = [field for field, _, _ in tokens(pb)]
    assert "EI_" not in pb
    assert "VED" not in pb
    assert "!22m" not in pb
    assert "!50m" not in pb
    assert fields[0] == 4


def test_camera_distance_matches_browser() -> None:
    """S1: the formula reproduced the browser's values for both cities at zoom 14."""
    assert camera_distance_m(30.2672, 14) == 27567.54547138515
    assert camera_distance_m(23.7806, 14) == 29208.542372413307
    assert camera_distance_m(30.2672, 16) == pytest.approx(27567.54547138515 / 4)
    assert camera_distance_m(30.2672, 13) == pytest.approx(27567.54547138515 * 2)


def fixed(value: float) -> str:
    """Shortest round-trip digits, written without an exponent."""
    return format(Decimal(repr(value)), "f")


def test_pb_never_uses_scientific_notation() -> None:
    pb = SearchPb(center=GeoPoint(lat=-0.00001, lng=0.00005), zoom=21, page_size=20, offset=0)
    rendered = pb.render()
    assert "!2d0.00005!3d-0.00001!" in rendered
    distance = rendered.split("!1d")[1].split("!")[0]
    assert "e" not in distance.lower()
    assert float(distance) == camera_distance_m(-0.00001, 21)
    pole = SearchPb(center=GeoPoint(lat=90.0, lng=0.0), zoom=21, page_size=20, offset=0).render()
    tiny = pole.split("!1d")[1].split("!")[0]
    assert "e" not in tiny.lower()
    assert tiny.startswith("0.0000000000000")
    assert float(tiny) == camera_distance_m(90.0, 21)


def test_pb_dhaka_centre_and_page_size() -> None:
    pb = SearchPb(center=DHAKA, zoom=15, page_size=40, offset=80, viewport_px=(800, 600)).render()
    assert "!1d14604.271186206654!2d90.4074!3d23.7806!3m2!1i800!2i600!" in pb
    assert "!7i40!8i80!" in pb


@pytest.mark.parametrize(
    "kwargs",
    [
        {"zoom": 0},
        {"zoom": 22},
        {"page_size": 0},
        {"page_size": 101},
        {"offset": -20},
        {"viewport_px": (0, 768)},
    ],
)
def test_pb_rejects_invalid_inputs(kwargs: dict[str, object]) -> None:
    values: dict[str, object] = {"center": AUSTIN, "zoom": 14, "page_size": 20, "offset": 0}
    values.update(kwargs)
    with pytest.raises(ValueError, match="must"):
        SearchPb(**values)  # type: ignore[arg-type]


@given(
    st.floats(min_value=-85, max_value=85),
    st.floats(min_value=-180, max_value=180),
    st.integers(min_value=1, max_value=21),
    st.integers(min_value=1, max_value=100),
    st.integers(min_value=0, max_value=1_000),
)
def test_pb_always_well_formed(lat: float, lng: float, zoom: int, size: int, offset: int) -> None:
    pb = SearchPb(center=GeoPoint(lat=lat, lng=lng), zoom=zoom, page_size=size, offset=offset)
    rendered = pb.render()
    assert_well_formed(rendered)
    assert f"!2d{fixed(lng)}!3d{fixed(lat)}!" in rendered
    assert "e" not in rendered.split("!4f")[0]
    assert ("!8i" in rendered) is (offset > 0)
