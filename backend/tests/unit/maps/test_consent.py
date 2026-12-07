"""ConsentHandler: reject, never accept; form first, then the 12-language label table (02 §7)."""

import pytest

from leadatlas.maps import consent
from leadatlas.maps.consent import (
    ConsentHandler,
    ConsentOutcome,
    Control,
    choose_control,
    is_reject_label,
    parse_probe,
)
from tests.fakes import FakeClock
from tests.unit.maps.collector_support import PageScript, ScriptedPage

CONSENT_URL = "https://consent.google.com/ml?continue=https://www.google.com/maps"
ACTION = "https://consent.google.com/save"
AFTER = "https://www.google.com/maps/search/coffee/@1,2,14z?hl=en"

ACCEPT_AND_REJECT = {
    "en": ("Accept all", "Reject all"),
    "de": ("Alle akzeptieren", "Alle ablehnen"),
    "fr": ("Tout accepter", "Tout refuser"),
    "es": ("Aceptar todo", "Rechazar todo"),
    "it": ("Accetta tutto", "Rifiuta tutto"),
    "pt": ("Aceitar tudo", "Rejeitar tudo"),
    "nl": ("Alles accepteren", "Alles afwijzen"),
    "pl": ("Zaakceptuj wszystko", "Odrzuć wszystko"),
    "tr": ("Tümünü kabul et", "Tümünü reddet"),
    "bn": ("সব গ্রহণ করুন", "সব প্রত্যাখ্যান করুন"),
    "hi": ("सभी स्वीकार करें", "सभी अस्वीकार करें"),
    "ar": ("قبول الكل", "رفض الكل"),
}


def _control(index: int, text: str, action: str = ACTION) -> dict[str, object]:
    return {"index": index, "text": text, "form_action": action, "hidden": [["x", str(index)]]}


def _page(controls: list[dict[str, object]], *, leaves: bool = True) -> ScriptedPage:
    script = PageScript(probes=[{"consent_form": True, "controls": controls}])

    def leave(page: ScriptedPage) -> None:
        page.set_url(AFTER)
        page.script.probes = [{"consent_form": False, "controls": []}]

    script.on_click = leave if leaves else None
    page = ScriptedPage(script)
    page.set_url(CONSENT_URL)
    return page


@pytest.mark.parametrize("lang", sorted(ACCEPT_AND_REJECT))
async def test_consent_labels(lang: str) -> None:
    accept, reject = ACCEPT_AND_REJECT[lang]
    page = _page([_control(0, accept), _control(1, reject)])
    outcome = await ConsentHandler(FakeClock()).handle(page)
    assert outcome is ConsentOutcome.DISMISSED
    assert page.clicks == [1]


@pytest.mark.parametrize("lang", sorted(ACCEPT_AND_REJECT))
async def test_accept_only_page_is_wall(lang: str) -> None:
    accept, _ = ACCEPT_AND_REJECT[lang]
    page = _page([_control(0, accept), _control(1, "More options")])
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.WALL
    assert page.clicks == []


async def test_consent_form_action_first() -> None:
    page = _page([_control(0, "Decline", action=""), _control(1, "Alle ablehnen")])
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.DISMISSED
    assert page.clicks == [1]


async def test_label_outside_form_is_the_fallback() -> None:
    page = _page([_control(0, "Accept all"), _control(1, "  DECLINE\n", action="")])
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.DISMISSED
    assert page.clicks == [1]


async def test_form_hook_wins_when_known(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(consent, "REJECT_FORM_HOOKS", (("x", "0"),))
    page = _page([_control(0, "Ohne Worte"), _control(1, "Reject all")])
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.DISMISSED
    assert page.clicks == [0]


async def test_consent_wall_cases() -> None:
    clock = FakeClock()
    stuck = _page([_control(0, "Reject all")], leaves=False)
    assert await ConsentHandler(clock).handle(stuck) is ConsentOutcome.WALL
    assert stuck.clicks == [0]  # one click only
    assert sum(clock.sleeps) == pytest.approx(10.0)
    nothing = _page([])
    assert await ConsentHandler(FakeClock()).handle(nothing) is ConsentOutcome.WALL


async def test_click_that_fails_is_wall() -> None:
    page = _page([_control(0, "Reject all")])

    async def no_click(script: str, arg: object = None) -> object:
        return False if arg is not None and isinstance(arg, list) else await real(script, arg)

    real = page.evaluate
    page.evaluate = no_click  # type: ignore[method-assign]
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.WALL


async def test_click_goes_through_when_the_control_still_matches() -> None:
    """The page did not change since the probe: the reject control is clicked."""
    shown = [_control(0, "Accept all"), _control(1, "Reject all")]
    page = _page(shown)
    page.script.click_controls = [shown]
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.DISMISSED
    assert page.clicks == [1]


@pytest.mark.parametrize(
    "now",
    [
        [_control(0, "Accept all"), _control(1, "Reject all")],  # re-rendered: accept came first
        [_control(0, "Reject all ")],  # the label itself changed
        [_control(0, "More options")],  # a different control took the index
    ],
)
async def test_click_refuses_a_control_that_no_longer_matches(now: list[dict[str, object]]) -> None:
    """The page re-rendered between the probe and the click: nothing is clicked (never accept)."""
    page = _page([_control(0, "Reject all")])
    page.script.click_controls = [now]
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.WALL
    assert page.clicks == []


# ------------------------------------------------- outside the label table (decision b)


UNKNOWN_LANGUAGE = {
    "ja": ("すべて同意", "すべて拒否"),
    "ko": ("모두 동의", "모두 거부"),
    "ru": ("Принять все", "Отклонить все"),
}
"""Consent buttons in languages the reject table does not cover."""


@pytest.mark.parametrize("lang", sorted(UNKNOWN_LANGUAGE))
async def test_consent_in_an_unknown_language_is_a_wall(lang: str) -> None:
    """Decision (b): outside the 12-language table no button is guessed, not even the real reject
    button. The page stays a ``CONSENT_WALL`` (accepted deviation from 02 §7 step 1)."""
    accept, reject = UNKNOWN_LANGUAGE[lang]
    page = _page([_control(0, accept), _control(1, reject)])
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.WALL
    assert page.clicks == []


async def test_first_button_of_a_consent_form_is_never_the_fallback() -> None:
    """02 §7 step 1's "first button of the first form" fallback is deliberately not implemented."""
    page = _page([_control(0, "Save choices")], leaves=False)
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.WALL
    assert page.clicks == []


async def test_not_present() -> None:
    page = ScriptedPage(PageScript(probes=[{"consent_form": False, "controls": []}]))
    page.set_url(AFTER)
    assert await ConsentHandler(FakeClock()).handle(page) is ConsentOutcome.NOT_PRESENT
    empty = ScriptedPage(PageScript())
    empty.set_url(AFTER)
    assert await ConsentHandler(FakeClock()).handle(empty) is ConsentOutcome.NOT_PRESENT


def test_consent_host_alone_is_present() -> None:
    probe = parse_probe({"consent_form": False, "controls": [], "url": CONSENT_URL}, "x")
    assert probe.present


def test_hindi_accept_does_not_match_reject_stem() -> None:
    assert not is_reject_label("सभी स्वीकार करें")
    assert is_reject_label("सभी अस्वीकार करें")
    assert not is_reject_label("")


def test_parse_probe_defensive() -> None:
    raw = {
        "url": 3,
        "consent_form": "yes",
        "controls": [{"index": "1"}, {"index": 2, "text": 5, "hidden": [["a"], ["b", "c"]]}, 7],
    }
    probe = parse_probe(raw, "fallback")
    assert probe.url == "fallback"
    assert not probe.consent_form
    assert probe.controls == (Control(2, "", "", (("b", "c"),)),)
    assert parse_probe("nope", "u").controls == ()


def test_choose_control_none() -> None:
    assert choose_control([Control(0, "Accept all", ACTION, ())]) is None
