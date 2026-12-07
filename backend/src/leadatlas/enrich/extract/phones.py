"""Phone extraction from one page (04-enrich.md section 6.2)."""

from collections.abc import Iterable
from itertools import islice
from urllib.parse import unquote

import phonenumbers
from phonenumbers import Leniency, PhoneNumberFormat, PhoneNumberMatcher

from leadatlas.domain import PageDoc, SocialPlatform
from leadatlas.enrich.extract.credit import credit_before, is_credit
from leadatlas.enrich.extract.dom import parse_page
from leadatlas.enrich.extract.page import ParsedPage
from leadatlas.enrich.extract.phone_text import ascii_digits, is_labelled, prefilter
from leadatlas.enrich.extract.social_rules import parse_social_url
from leadatlas.enrich.extract.suffix import suffix_region
from leadatlas.enrich.extract.types import Evidence, PhoneCandidate, PhoneSource

MAX_CANDIDATES = 50
LIST_PAGE_TEXT_NUMBERS = 15
MAX_TEXT_MATCHES = 100
"""Matches read per region and text region; bounds the cost of number-dense pages."""
MAX_RAW_PHONE = 64
UNKNOWN_REGION = "ZZ"
_GENERIC_CCTLDS = frozenset(
    ["io", "co", "ai", "me", "tv", "cc", "fm", "ly", "to", "gg", "sh", "ws", "nu"]
)
_HREF_SCHEMES = ("tel:", "callto:")
_HREF_CUT = (";", ",", "?")


def cctld_region(site_domain: str | None) -> str | None:
    """Return the phone region implied by the site's ccTLD (``uk`` is ``GB``), if any."""
    if not site_domain:
        return None
    region = suffix_region(site_domain)
    if region is None or region.lower() in _GENERIC_CCTLDS:
        return None
    region = "GB" if region == "UK" else region
    return region if region in phonenumbers.SUPPORTED_REGIONS else None


def phone_regions(country_code: str | None, site_domain: str | None) -> tuple[str, ...]:
    """Return the regions for national-format parsing: listing country, then ccTLD region."""
    ordered = (country_code.upper() if country_code else None, cctld_region(site_domain))
    return tuple(dict.fromkeys(region for region in ordered if region))


def _region_of(number: phonenumbers.PhoneNumber) -> str:
    return phonenumbers.region_code_for_number(number) or UNKNOWN_REGION


def parse_valid(raw: str, regions: Iterable[str]) -> phonenumbers.PhoneNumber | None:
    """A1: parse with no region, then each region; return the first valid number."""
    raw = ascii_digits(raw.strip())
    if not raw or len(raw) > MAX_RAW_PHONE:
        return None
    for region in (None, *regions):
        try:
            number = phonenumbers.parse(raw, region)
        except phonenumbers.NumberParseException:
            continue
        if phonenumbers.is_valid_number(number):
            return number
    return None


def _e164(number: phonenumbers.PhoneNumber) -> str:
    number.extension = None
    return phonenumbers.format_number(number, PhoneNumberFormat.E164)


class _Collector:
    def __init__(self, page: ParsedPage, regions: tuple[str, ...]) -> None:
        self.page = page
        self.regions = regions
        self.found: dict[tuple[str, PhoneSource], PhoneCandidate] = {}

    def evidence(self, **flags: bool) -> Evidence:
        page = self.page
        return Evidence(page.url, page.page_kind, page.is_homepage, **flags)

    def add(self, candidate: PhoneCandidate) -> None:
        key = (candidate.e164, candidate.source)
        previous = self.found.get(key)
        if previous is None:
            self.found[key] = candidate
            return
        merged = previous.evidence.merge(candidate.evidence)
        international = previous.international or candidate.international
        self.found[key] = PhoneCandidate(
            previous.e164, previous.region, previous.source, merged, international
        )

    def add_raw(self, raw: str, source: PhoneSource, evidence: Evidence, needle: str = "") -> None:
        number = parse_valid(raw, self.regions)
        if number is not None:
            evidence = evidence.at(self.page.position_of(needle or raw))
            self.add(PhoneCandidate(_e164(number), _region_of(number), source, evidence))

    def from_markup(self) -> None:
        for anchor in self.page.anchors:
            evidence = self.evidence(
                from_href=True, in_footer=anchor.in_footer, in_credit=is_credit(anchor.context)
            )
            href = anchor.href.strip()
            scheme = next((s for s in _HREF_SCHEMES if href[: len(s)].lower() == s), None)
            if scheme is not None:
                raw = unquote(href[len(scheme) :])
                for cut in _HREF_CUT:
                    raw = raw.split(cut, 1)[0]
                self.add_raw(raw, PhoneSource.TEL_HREF, evidence, href)
                continue
            social = parse_social_url(href, base=self.page.url)
            if social and social.platform is SocialPlatform.WHATSAPP and social.handle.isdigit():
                self.add_raw("+" + social.handle, PhoneSource.WHATSAPP, evidence, href)
        for raw in self.page.jsonld.telephones:
            self.add_raw(raw, PhoneSource.JSONLD, self.evidence(in_structured=True))
        for element in self.page.elements:
            if "telephone" in (element.attr("itemprop") or "").lower().split():
                raw = element.attr("content") or element.text
                evidence = self.evidence(in_structured=True, in_footer=element.in_footer)
                self.add_raw(raw, PhoneSource.JSONLD, evidence)

    def from_text(self) -> None:
        for footer, spaced in ((False, self.page.spaced_main), (True, self.page.spaced_footer)):
            text = prefilter(spaced)
            taken: list[tuple[int, int]] = []
            for region in (*self.regions, UNKNOWN_REGION):
                matcher = PhoneNumberMatcher(text, region, leniency=Leniency.VALID)
                for match in islice(matcher, MAX_TEXT_MATCHES):
                    if any(match.start < end and start < match.end for start, end in taken):
                        continue
                    taken.append((match.start, match.end))
                    evidence = self.evidence(
                        in_footer=footer,
                        in_credit=credit_before(text, match.start),
                        labelled=is_labelled(text, match.start),
                    ).at(self.page.position_of(match.raw_string))
                    international = match.raw_string.lstrip().startswith("+")
                    number = match.number
                    self.add(
                        PhoneCandidate(
                            _e164(number), _region_of(number), PhoneSource.TEXT, evidence,
                            international,
                        )
                    )  # fmt: skip

    def result(self) -> tuple[PhoneCandidate, ...]:
        candidates = list(self.found.values())
        markup = {c.e164 for c in candidates if c.source is not PhoneSource.TEXT}
        text_only = {c.e164 for c in candidates if c.e164 not in markup}
        if len(text_only) > LIST_PAGE_TEXT_NUMBERS:
            candidates = [
                c
                for c in candidates
                if c.source is not PhoneSource.TEXT or c.evidence.labelled or c.e164 in markup
            ]
        return tuple(candidates[:MAX_CANDIDATES])


def phones_from_parsed(
    page: ParsedPage, *, regions: tuple[str, ...] = ()
) -> tuple[PhoneCandidate, ...]:
    """Return the phone candidates of an already parsed page (see ``extract_phones``)."""
    collector = _Collector(page, regions)
    collector.from_markup()
    collector.from_text()
    return collector.result()


def extract_phones(doc: PageDoc, *, regions: tuple[str, ...] = ()) -> tuple[PhoneCandidate, ...]:
    """Return valid phone numbers of ``doc`` in E.164, one candidate per (number, source).

    ``regions`` (listing country first, then the ccTLD region) allow national-format numbers;
    with none, only international-format numbers are found. National-format text numbers are
    marked ``international=False`` and filtered by rule A2 during ranking.
    """
    return phones_from_parsed(parse_page(doc), regions=regions)
