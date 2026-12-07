"""Block classification, empty-shape check and the empty guard (02-maps.md section 8)."""

import json

import pytest

from leadatlas.domain import BlockKind, BlockSignal, CellQuery
from leadatlas.maps.empty_guard import EmptyGuard, EmptyJudgement
from leadatlas.maps.parser_types import ParserLimits
from leadatlas.maps.signals import (
    EmptyShape,
    classify_http,
    classify_page,
    empty_shape,
    has_consent_form,
    is_prefixed,
    make_signal,
)
from leadatlas.maps.transport import TransportResponse
from tests.fakes import FakeClock
from tests.fakes.google_server import (
    CAPTCHA_HTML,
    UNUSUAL_TRAFFIC_HTML,
    consent_html,
    empty_body,
    search_body,
    synth_records,
)
from tests.unit.maps.collector_support import make_query

URL = "https://www.google.com/search"
PAYLOAD = search_body(synth_records(2))


def _resp(
    status: int, body: str = "", *, url: str = URL, location: str | None = None
) -> TransportResponse:
    return TransportResponse(status, url, "text/html", body, location)


@pytest.mark.parametrize(
    ("resp", "kind", "detail"),
    [
        (_resp(200, CAPTCHA_HTML), BlockKind.CAPTCHA, "captcha_marker"),
        (_resp(302, location="https://www.google.com/sorry/index?x"), BlockKind.UNUSUAL_TRAFFIC,
         "sorry_path"),
        (_resp(200, url="https://www.google.com/sorry/index"), BlockKind.UNUSUAL_TRAFFIC,
         "sorry_path"),
        (_resp(200, UNUSUAL_TRAFFIC_HTML), BlockKind.UNUSUAL_TRAFFIC, "unusual_traffic_text"),
        (_resp(429), BlockKind.HTTP_429, "status_429"),
        (_resp(403), BlockKind.HTTP_403, "status_403"),
        (_resp(302, location="https://consent.google.com/ml?continue=x"), BlockKind.CONSENT_WALL,
         "consent_redirect"),
        (_resp(200, url="https://consent.youtube.com/m"), BlockKind.CONSENT_WALL,
         "consent_redirect"),
        (_resp(200, consent_html(["Alle ablehnen"])), BlockKind.CONSENT_WALL, "consent_form"),
        (_resp(503), BlockKind.HTTP_5XX, "status_5xx"),
        (_resp(200, "<html><body>x</body></html>"), BlockKind.BOT_WALL, "not_json"),
        (_resp(200, ""), BlockKind.BOT_WALL, "not_json"),
        (_resp(404, "x"), BlockKind.BOT_WALL, "status_404"),
        (_resp(302, location="https://elsewhere.example/"), BlockKind.BOT_WALL, "status_302"),
        (_resp(204, PAYLOAD), BlockKind.BOT_WALL, "status_204"),
    ],
)  # fmt: skip
def test_classify_http(resp: TransportResponse, kind: BlockKind, detail: str) -> None:
    verdict = classify_http(resp)
    assert verdict is not None
    assert (verdict.kind, verdict.detail) == (kind, detail)


def test_valid_payload_is_not_a_block() -> None:
    assert classify_http(_resp(200, PAYLOAD)) is None
    assert classify_http(_resp(200, "﻿  " + PAYLOAD)) is None


def test_captcha_marker_beats_status() -> None:
    verdict = classify_http(_resp(429, CAPTCHA_HTML))
    assert verdict is not None and verdict.kind is BlockKind.CAPTCHA


def test_markers_ignored_inside_payload() -> None:
    records = synth_records(1)
    records[0][11] = "Cafe unusual traffic g-recaptcha"
    body = search_body(records)
    assert is_prefixed(body)
    assert classify_http(_resp(200, body)) is None


def test_markers_only_in_first_200k_chars() -> None:
    body = "<html>" + " " * 200_100 + "unusual traffic</html>"
    verdict = classify_http(_resp(200, body))
    assert verdict is not None and verdict.kind is BlockKind.BOT_WALL


def test_consent_form_scan() -> None:
    assert has_consent_form('<form method="post" action="https://consent.google.com/s">')
    assert not has_consent_form("<form action='/search'><p>consent.google</p></form>")
    assert not has_consent_form("<form action=")


@pytest.mark.parametrize(
    ("url", "html", "status", "kind"),
    [
        ("https://www.google.com/", CAPTCHA_HTML, 200, BlockKind.CAPTCHA),
        ("https://www.google.com/sorry/index", "", 200, BlockKind.UNUSUAL_TRAFFIC),
        ("https://www.google.com/maps", "", 429, BlockKind.HTTP_429),
        ("https://www.google.com/maps", "", 403, BlockKind.HTTP_403),
        ("https://consent.google.com/m", "", 200, BlockKind.CONSENT_WALL),
        ("https://www.google.com/maps", "", 500, BlockKind.HTTP_5XX),
    ],
)
def test_classify_page(url: str, html: str, status: int, kind: BlockKind) -> None:
    verdict = classify_page(url, html, status)
    assert verdict is not None and verdict.kind is kind


def test_classify_page_clean() -> None:
    assert classify_page("https://www.google.com/maps/search/x", "<html>ok</html>", 200) is None
    assert classify_page("https://www.google.com/maps/search/x", None, None) is None


# ---------------------------------------------------------------- Maps documents (decision c)

MAPS_SEARCH = "https://www.google.com/maps/search/coffee/@30.2672,-97.7431,14z?hl=en"
MAPS_PLACE = "https://www.google.com/maps/place/Unusual+Traffic+Bar/data=!4m2!3m1!1s0x1:0x2"
GRILL_FEED = (
    "<html><head><title>coffee shop - Google Maps</title></head><body>"
    '<div role="feed"><a href="/maps/place/a">Unusual Traffic Bar &amp; Grill</a></div>'
    "</body></html>"
)
"""A Maps results document whose feed lists a business with an unlucky name."""


@pytest.mark.parametrize("url", [MAPS_SEARCH, MAPS_PLACE, "https://maps.google.com/maps/place/x"])
def test_maps_document_body_is_never_a_block_marker(url: str) -> None:
    """Decision (c): a Maps document lists businesses; what it says about them is not a block,
    so "Unusual Traffic Bar & Grill" is never mistaken for a refusal."""
    assert classify_page(url, GRILL_FEED, 200) is None
    assert classify_page(url, CAPTCHA_HTML, 200) is None  # markup alone proves nothing there


def test_maps_document_title_and_sorry_url_still_block() -> None:
    """On a Maps document the text markers apply to the ``<title>`` and the ``/sorry/`` URL."""
    titled = "<html><head><title>Unusual traffic detected from your network</title></head></html>"
    verdict = classify_page(MAPS_SEARCH, titled, 200)
    assert verdict is not None and verdict.kind is BlockKind.UNUSUAL_TRAFFIC
    sorry = classify_page("https://www.google.com/sorry/index?continue=x", "<html></html>", 200)
    assert sorry is not None and sorry.detail == "sorry_path"
    untitled = "<html><head></head><body>unusual traffic g-recaptcha</body></html>"
    assert classify_page(MAPS_PLACE, untitled, 200) is None  # no title: nothing to read


def test_consent_form_on_a_maps_document_is_still_a_wall() -> None:
    page = "<html><head><title>coffee shop - Google Maps</title></head>" + consent_html(["x"])
    verdict = classify_page(MAPS_SEARCH, page, 200)
    assert verdict is not None and verdict.kind is BlockKind.CONSENT_WALL


def test_non_maps_documents_keep_their_body_markers() -> None:
    """Outside Maps nothing in a document is a business listing: the whole text is read."""
    verdict = classify_page("https://www.google.com/", GRILL_FEED, 200)
    assert verdict is not None and verdict.kind is BlockKind.UNUSUAL_TRAFFIC
    other = classify_page("https://www.google.com/", CAPTCHA_HTML, 200)
    assert other is not None and other.kind is BlockKind.CAPTCHA


def test_empty_clean_vs_anomaly() -> None:
    limits = ParserLimits()
    assert empty_shape(empty_body(), limits) is EmptyShape.CLEAN
    assert empty_shape(")]}'\n" + json.dumps([None, "x" * 30_000]), limits) is EmptyShape.ANOMALY
    assert empty_shape(")]}'\n{}", limits) is EmptyShape.ANOMALY
    assert empty_shape(")]}'\n[1, 2]", limits) is EmptyShape.ANOMALY
    assert empty_shape(")]}'\n[1, 2", limits) is EmptyShape.ANOMALY


def test_make_signal_cuts_detail() -> None:
    clock = FakeClock()
    signal = make_signal(BlockKind.BOT_WALL, "google.search", "x" * 500, clock)
    assert signal.detail is not None and len(signal.detail) == 200
    assert signal.observed_at == clock.now()


# ---------------------------------------------------------------- empty guard


class Control:
    def __init__(self, records: int, block: BlockSignal | None = None) -> None:
        self.records = records
        self.block = block
        self.queries: list[CellQuery] = []

    async def __call__(self, query: CellQuery) -> tuple[int, BlockSignal | None]:
        self.queries.append(query)
        return self.records, self.block


async def _empties(guard: EmptyGuard, control: Control, n: int) -> list[EmptyJudgement]:
    return [await guard.judge_empty(control) for _ in range(n)]


async def test_empty_guard_control_passes() -> None:
    guard = EmptyGuard(limit=5, clock=FakeClock(), target="google.search")
    good = make_query(keyword="good")
    await guard.record_page0(good, 20)
    control = Control(12)
    judgements = await _empties(guard, control, 6)
    assert all(j.block is None for j in judgements)
    assert control.queries == [good]
    assert "empty_control_passed" in judgements[4].warnings
    # streak reset: the next control comes only after five more empties
    await _empties(guard, control, 4)
    assert len(control.queries) == 2


async def test_empty_guard_control_fails() -> None:
    guard = EmptyGuard(limit=5, clock=FakeClock(), target="google.search")
    await guard.record_page0(make_query(), 20)
    judgements = await _empties(guard, Control(3), 5)
    assert all(j.block is None for j in judgements[:4])
    fifth = judgements[4].block
    assert fifth is not None and fifth.kind is BlockKind.EMPTY_ANOMALY
    assert fifth.detail == "control_failed"


async def test_empty_guard_control_block_is_passed_on() -> None:
    clock = FakeClock()
    guard = EmptyGuard(limit=2, clock=clock, target="google.search")
    await guard.record_page0(make_query(), 20)
    signal = make_signal(BlockKind.HTTP_429, "google.search", "status_429", clock)
    judgements = await _empties(guard, Control(0, signal), 2)
    assert judgements[1].block == signal


async def test_empty_guard_without_last_good() -> None:
    guard = EmptyGuard(limit=5, clock=FakeClock(), target="google.search")
    await guard.record_page0(make_query(), 3)  # too thin to be a control query
    control = Control(0)
    judgements = await _empties(guard, control, 5)
    assert judgements[4].warnings == ("empty_cell", "empty_streak_unverified")
    assert control.queries == []


async def test_empty_guard_latches_after_a_failed_control() -> None:
    """Decision (d): once a control failed, empty cells stay ``EMPTY_ANOMALY`` blocks, each one
    re-checked by a control search, until a control search passes."""
    guard = EmptyGuard(limit=5, clock=FakeClock(), target="google.search")
    await guard.record_page0(make_query(), 20)
    control = Control(3)  # the control keeps coming back thin
    judgements = await _empties(guard, control, 5)
    assert judgements[4].block is not None and judgements[4].block.detail == "control_failed"
    latched = await _empties(guard, control, 2)
    assert [j.block is not None for j in latched] == [True, True]  # no longer "empty_cell"
    assert [j.warnings for j in latched] == [(), ()]
    assert len(control.queries) == 3  # every latched empty cell ran a control, not every fifth
    control.records = 15
    released = await guard.judge_empty(control)
    assert released.block is None
    assert "empty_control_passed" in released.warnings
    clean = await guard.judge_empty(control)
    assert (clean.block, clean.warnings) == (None, ("empty_cell",))  # unlatched: as before
    assert len(control.queries) == 4


async def test_blocked_control_keeps_the_latch() -> None:
    """A control that is itself blocked says nothing about the empties: the guard stays latched."""
    clock = FakeClock()
    guard = EmptyGuard(limit=1, clock=clock, target="google.search")
    await guard.record_page0(make_query(), 20)
    signal = make_signal(BlockKind.HTTP_429, "google.search", "status_429", clock)
    judged = await guard.judge_empty(Control(0, signal))
    assert judged.block == signal
    thin = await guard.judge_empty(Control(2))
    assert thin.block is not None and thin.block.detail == "control_failed"
