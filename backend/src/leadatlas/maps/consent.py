"""``ConsentHandler``: dismiss Google's cookie interstitial by rejecting, never accepting (02 §7).

Detection is language-free (consent host or a form posting to ``consent.google``). Dismissal
clicks at most one control per call: first a reject control of a consent form, then any control
whose label is in the multilingual reject table. Nothing matched means ``WALL``: a page in a
language outside the table stays a ``CONSENT_WALL``, and 02 §7 step 1's fallback ("the first
button of the first form") is deliberately not implemented (accepted deviation, decisions-phase1
W2-4). The table is data; the exact strings Google shows are UNVERIFIED (spike S2 saw no consent
page from a BD IP). There is no accept-word exclusion list: the Hindi reject stem contains the
accept stem. The click itself re-checks the control's label in the page, right before clicking.
"""

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from leadatlas.domain import Clock
from leadatlas.maps.browser import MapsPage
from leadatlas.maps.page_scripts import CONSENT_CLICK, CONSENT_CONTROLS, CONSENT_PROBE
from leadatlas.maps.tuning import CONSENT_LEAVE_WAIT_S, CONSENT_POLL_S
from leadatlas.maps.urls import is_consent_host

CONSENT_FORM_ACTION = "consent.google"


class ConsentOutcome(StrEnum):
    """Result of one ``handle`` call."""

    NOT_PRESENT = "not_present"
    DISMISSED = "dismissed"
    WALL = "wall"


@dataclass(frozen=True, slots=True)
class RejectLabel:
    """A reject control's full label and the stem that also matches as a substring."""

    label: str
    stem: str


REJECT_LABELS: Mapping[str, tuple[RejectLabel, ...]] = {
    "en": (RejectLabel("reject all", "reject"), RejectLabel("decline", "decline")),
    "de": (RejectLabel("alle ablehnen", "ablehnen"),),
    "fr": (RejectLabel("tout refuser", "refuser"),),
    "es": (RejectLabel("rechazar todo", "rechazar"),),
    "it": (RejectLabel("rifiuta tutto", "rifiuta"),),
    "pt": (RejectLabel("rejeitar tudo", "rejeitar"), RejectLabel("recusar tudo", "recusar")),
    "nl": (RejectLabel("alles afwijzen", "afwijzen"), RejectLabel("weigeren", "weigeren")),
    "pl": (RejectLabel("odrzuć wszystko", "odrzuć"),),
    "tr": (RejectLabel("tümünü reddet", "reddet"),),
    "bn": (RejectLabel("সব প্রত্যাখ্যান করুন", "প্রত্যাখ্যান"),),
    "hi": (RejectLabel("सभी अस्वीकार करें", "अस्वीकार"),),
    "ar": (RejectLabel("رفض الكل", "رفض"),),
}
"""02 §7 label table (stems in the spec are bold); extend here without code changes."""

REJECT_FORM_HOOKS: tuple[tuple[str, str], ...] = ()
"""Hidden ``(name, value)`` inputs that mark a reject form. Empty: the hook is UNVERIFIED
(02 §7 step 1) and a wrong guess could press "accept", so until a capture confirms one the
form step matches reject labels inside consent forms only."""


def normalize_label(text: str) -> str:
    """NFKC, casefold, whitespace collapsed (02 §7 step 2)."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _normalized_table() -> tuple[tuple[str, str], ...]:
    return tuple(
        (normalize_label(item.label), normalize_label(item.stem))
        for labels in REJECT_LABELS.values()
        for item in labels
    )


def is_reject_label(text: str) -> bool:
    """Whether a control text equals a reject label or contains one of the stems."""
    value = normalize_label(text)
    if not value:
        return False
    return any(value == label or stem in value for label, stem in _normalized_table())


@dataclass(frozen=True, slots=True)
class Control:
    """One clickable element reported by ``CONSENT_PROBE``."""

    index: int
    text: str
    form_action: str
    hidden: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Probe:
    """What the page shows: its URL, whether a consent form exists, and its controls."""

    url: str
    consent_form: bool
    controls: tuple[Control, ...]

    @property
    def present(self) -> bool:
        """Whether a consent interstitial is showing."""
        return is_consent_host(self.url) or self.consent_form


def parse_probe(raw: object, fallback_url: str) -> Probe:
    """Read the probe result defensively; anything malformed gives an empty probe."""
    if not isinstance(raw, Mapping):
        return Probe(fallback_url, consent_form=False, controls=())
    url = raw.get("url")
    items = raw.get("controls")
    controls = tuple(
        _control(item)
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, Mapping) and isinstance(item.get("index"), int)
    )
    return Probe(
        url if isinstance(url, str) else fallback_url,
        consent_form=raw.get("consent_form") is True,
        controls=controls,
    )


def _control(item: Mapping[str, object]) -> Control:
    hidden = item.get("hidden")
    pairs = tuple(
        (str(p[0]), str(p[1]))
        for p in (hidden if isinstance(hidden, list) else [])
        if isinstance(p, list) and len(p) == 2  # noqa: PLR2004  # a (name, value) pair
    )
    text, action, index = item.get("text"), item.get("form_action"), item.get("index")
    return Control(
        index=index if isinstance(index, int) else -1,
        text=text if isinstance(text, str) else "",
        form_action=action if isinstance(action, str) else "",
        hidden=pairs,
    )


def choose_control(controls: Sequence[Control]) -> Control | None:
    """The one control to click: form hook, then a reject label in a consent form, then any."""
    in_form = [c for c in controls if CONSENT_FORM_ACTION in c.form_action]
    for control in in_form:
        if any(pair in REJECT_FORM_HOOKS for pair in control.hidden):
            return control
    for group in (in_form, controls):
        for control in group:
            if is_reject_label(control.text):
                return control
    return None


class ConsentHandler:
    """Detects and dismisses the consent interstitial on one page."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def probe(self, page: MapsPage) -> Probe:
        """Read the page's consent state."""
        return parse_probe(await page.evaluate(CONSENT_PROBE, CONSENT_CONTROLS), page.url)

    async def handle(
        self, page: MapsPage, *, wait_s: float = CONSENT_LEAVE_WAIT_S
    ) -> ConsentOutcome:
        """``NOT_PRESENT``, ``DISMISSED`` after one reject click, or ``WALL``.

        After the click it waits up to ``wait_s`` (at most 02 §7's 10 s) for the page to leave
        the consent host, measured on the clock with every probe included.
        """
        probe = await self.probe(page)
        if not probe.present:
            return ConsentOutcome.NOT_PRESENT
        control = choose_control(probe.controls)
        if control is None:
            return ConsentOutcome.WALL
        # The script clicks only while the element at that index still shows exactly this label.
        # A page that re-rendered in between can so never turn the click into "accept".
        clicked = await page.evaluate(
            CONSENT_CLICK, [CONSENT_CONTROLS, control.index, control.text]
        )
        if clicked is not True:
            return ConsentOutcome.WALL
        end = self._clock.now() + timedelta(seconds=wait_s)
        while True:
            left = max((end - self._clock.now()).total_seconds(), 0.0)
            if left <= 0:
                return ConsentOutcome.WALL
            await self._clock.sleep(min(CONSENT_POLL_S, left))
            if not (await self.probe(page)).present:
                return ConsentOutcome.DISMISSED
