"""E5: the three formats carry identical canonical values for generated leads (Hypothesis)."""

import asyncio
from typing import Any

from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export import build_row, columns_for
from leadatlas.export.guard import DDE_RE, TRIGGERS
from tests.unit.export.fixture_leads import fixture_leads
from tests.unit.export.helpers import decode_csv, decode_ndjson, decode_xlsx, export_bytes

FULL = columns_for(ExportProfile.FULL)
TEXT = st.text(alphabet=st.characters(codec="utf-8"), min_size=1, max_size=40)
OPT_TEXT = st.none() | TEXT


def _not_ambiguous(value: str | None) -> bool:
    """The accepted 07 §3.2 ambiguity: an original apostrophe followed by a trigger."""
    if value is None:
        return True
    stripped = value.strip(" \t\r\n\x0b\x0c")
    if not stripped.startswith("'"):
        return True
    rest = stripped[1:]
    return rest[:1] not in TRIGGERS | {" ", "\u00a0"} and DDE_RE.match(rest) is None


@st.composite
def leads(draw: st.DrawFn) -> LeadView:
    base = draw(st.sampled_from(fixture_leads()))
    name = draw(TEXT.filter(lambda s: s.strip() != ""))
    street, city, desc = draw(OPT_TEXT), draw(OPT_TEXT), draw(OPT_TEXT)
    categories = tuple(draw(st.lists(TEXT, max_size=4)))
    attrs = draw(st.dictionaries(TEXT, st.lists(TEXT, max_size=3).map(tuple), max_size=3))
    lat = draw(st.none() | st.floats(-90, 90, allow_nan=False))
    rating = draw(st.none() | st.floats(0, 5, allow_nan=False))
    reviews = draw(st.none() | st.integers(0, 10**9))
    for value in (
        name,
        street,
        city,
        desc,
        *categories,
        *attrs,
        *[i for v in attrs.values() for i in v],
    ):
        assume(_not_ambiguous(value))
    location: dict[str, Any] | None = None if lat is None else {"lat": lat, "lng": -lat / 2}
    place = base.place.model_dump() | {
        "name": name,
        "address": base.place.address.model_dump() | {"street": street, "city": city},
        "description": desc,
        "categories": categories,
        "attributes": attrs,
        "location": location,
        "rating": rating,
        "review_count": reviews,
    }
    return LeadView.model_validate(base.model_dump() | {"place": place})


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(leads(), min_size=1, max_size=4), st.booleans())
def test_three_formats_decode_to_build_row(batch: list[LeadView], excel_text: bool) -> None:
    expected = [build_row(lead, FULL) for lead in batch]

    async def run() -> tuple[bytes, bytes, bytes]:
        _, c = await export_bytes(batch, ExportFormat.CSV, excel_text=excel_text)
        _, n = await export_bytes(batch, ExportFormat.JSON)
        _, x = await export_bytes(batch, ExportFormat.XLSX)
        return c, n, x

    csv_b, nd_b, xl_b = asyncio.run(run())
    assert decode_ndjson(nd_b, FULL) == expected
    assert decode_csv(csv_b, FULL) == expected
    assert decode_xlsx(xl_b, FULL) == expected
