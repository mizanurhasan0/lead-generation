"""Email extraction from one page, all sources of 04-enrich.md section 6.1."""

import re
from collections import Counter
from urllib.parse import unquote

import structlog

from leadatlas.domain import PageDoc
from leadatlas.enrich.extract.credit import credit_before, is_credit
from leadatlas.enrich.extract.dom import parse_page
from leadatlas.enrich.extract.email_filters import (
    is_asset_name,
    junk_reason,
    repair_email,
    validate_email,
)
from leadatlas.enrich.extract.email_scan import (
    deobfuscate,
    prepare_text,
    scan_bare_words,
    scan_emails,
)
from leadatlas.enrich.extract.page import ParsedPage
from leadatlas.enrich.extract.suffix import registrable_domain
from leadatlas.enrich.extract.types import EmailCandidate, EmailSource, Evidence

MAX_CANDIDATES = 200
_CF_HREF = "/cdn-cgi/l/email-protection#"
_HEX = re.compile(r"[0-9a-fA-F]{6,512}")
_SPLIT = re.compile(r"[,;]")
_META_KEYS = frozenset({"email", "og:email", "business:contact_data:email", "reply-to"})
_log = structlog.get_logger(__name__)


def decode_cfemail(hex_text: str) -> str | None:
    """Decode a Cloudflare-protected address: first byte is the XOR key for the rest."""
    hex_text = hex_text.strip()
    if len(hex_text) % 2 or not _HEX.fullmatch(hex_text):
        return None
    data = bytes.fromhex(hex_text)
    try:
        return bytes(byte ^ data[0] for byte in data[1:]).decode("utf-8")
    except UnicodeDecodeError:
        return None


def _strip_mailto(value: str) -> str:
    value = value.strip()
    return value[7:] if value[:7].lower() == "mailto:" else value


class _Collector:
    def __init__(self, page: ParsedPage) -> None:
        self.page = page
        self.own_domain = registrable_domain(page.url)
        self.found: dict[tuple[str, EmailSource], Evidence] = {}
        self.counts: Counter[str] = Counter()

    def evidence(self, **flags: bool) -> Evidence:
        page = self.page
        return Evidence(page.url, page.page_kind, page.is_homepage, **flags)

    def known(self, email: str) -> bool:
        return any(key[0] == email for key in self.found)

    def clean(self, raw: str, *, repair: bool) -> str | None:
        """Repair (text sources), validate and junk-filter one raw value."""
        if is_asset_name(raw):
            self.counts["f1_asset"] += 1
            return None
        email = validate_email(repair_email(raw) if repair else raw)
        if email is None:
            self.counts["invalid"] += 1
            return None
        reason = junk_reason(email, own_domain=self.own_domain)
        if reason is not None:
            self.counts[reason] += 1
            return None
        return email

    def add(
        self, raw: str, source: EmailSource, evidence: Evidence, *, repair: bool, needle: str = ""
    ) -> None:
        email = self.clean(raw, repair=repair)
        if email is not None:
            self.put(email, source, evidence, needle or raw)

    def put(self, email: str, source: EmailSource, evidence: Evidence, needle: str) -> None:
        evidence = evidence.at(self.page.position_of(needle, email))
        key = (email, source)
        if key in self.found:
            self.found[key] = self.found[key].merge(evidence)
        elif len(self.found) < MAX_CANDIDATES:
            self.found[key] = evidence

    def from_markup(self) -> None:
        for anchor in self.page.anchors:
            credit = is_credit(anchor.context)
            evidence = self.evidence(from_href=True, in_footer=anchor.in_footer, in_credit=credit)
            href = anchor.href
            if href[:7].lower() == "mailto:":
                for part in _SPLIT.split(unquote(href[7:]).split("?", 1)[0]):
                    self.add(part, EmailSource.MAILTO, evidence, repair=False)
            elif _CF_HREF in href:
                hex_text = href.split("#", 1)[1]
                decoded = decode_cfemail(hex_text)
                if decoded:
                    self.add(decoded, EmailSource.CFEMAIL, evidence, repair=False, needle=hex_text)
        for value in self.page.jsonld.emails:
            evidence = self.evidence(in_structured=True)
            self.add(_strip_mailto(value), EmailSource.JSONLD, evidence, repair=False)
        self._from_elements()
        for tag in self.page.meta:
            if tag.key in _META_KEYS and tag.content:
                self.add(
                    _strip_mailto(tag.content), EmailSource.ATTR, self.evidence(), repair=False
                )

    def _from_elements(self) -> None:
        for element in self.page.elements:
            footer, credit = element.in_footer, is_credit(element.context)
            evidence = self.evidence(in_footer=footer, in_credit=credit)
            if cf := element.attr("data-cfemail"):
                decoded = decode_cfemail(cf)
                if decoded:
                    self.add(decoded, EmailSource.CFEMAIL, evidence, repair=False, needle=cf)
            if "email" in (element.attr("itemprop") or "").lower().split():
                value = element.attr("content") or element.text
                structured = self.evidence(in_footer=footer, in_credit=credit, in_structured=True)
                self.add(_strip_mailto(value), EmailSource.JSONLD, structured, repair=False)
            for name in ("data-email", "data-mail"):
                if attr_value := element.attr(name):
                    self.add(_strip_mailto(attr_value), EmailSource.ATTR, evidence, repair=False)
            user, domain = element.attr("data-user"), element.attr("data-domain")
            if user and domain:
                self.add(f"{user}@{domain}", EmailSource.ATTR, evidence, repair=False)

    def from_text(self) -> None:
        page = self.page
        regions = (
            (False, page.spaced_main, page.joined_main),
            (True, page.spaced_footer, page.joined_footer),
        )
        pass_a: set[str] = set()
        for footer, spaced, _ in regions:
            text = prepare_text(spaced)
            for hit in scan_emails(text):
                pass_a.add(hit.raw.lower())
                if (email := self.clean(hit.raw, repair=True)) is not None:
                    credit = credit_before(text, hit.start)
                    self.put(
                        email,
                        EmailSource.TEXT,
                        self.evidence(in_footer=footer, in_credit=credit),
                        hit.raw,
                    )
        for footer, _, joined in regions:
            text = prepare_text(joined)
            for hit in scan_emails(text):
                lowered = hit.raw.lower()
                if any(address in lowered for address in pass_a):
                    continue
                credit = credit_before(text, hit.start)
                evidence = self.evidence(in_footer=footer, in_credit=credit)
                self.add(hit.raw, EmailSource.TEXT, evidence, repair=True)
        for footer, spaced, joined in regions:
            self._deobfuscated(footer, spaced, joined)

    def _deobfuscated(self, footer: bool, spaced: str, joined: str) -> None:
        prepared = prepare_text(spaced)
        text = deobfuscate(prepared)
        hits = [(hit, text) for hit in scan_emails(text)] if text != prepared else []
        lines = deobfuscate(prepare_text(joined))
        hits += [(hit, lines) for hit in scan_bare_words(lines)]
        for hit, source_text in hits:
            email = self.clean(hit.raw, repair=True)
            if email is None or self.known(email):
                continue
            credit = credit_before(source_text, hit.start)
            evidence = self.evidence(in_footer=footer, in_credit=credit)
            self.put(email, EmailSource.DEOBFUSCATED, evidence, hit.raw)


def emails_from_parsed(page: ParsedPage) -> tuple[EmailCandidate, ...]:
    """Return the email candidates of an already parsed page (see ``extract_emails``)."""
    collector = _Collector(page)
    collector.from_markup()
    collector.from_text()
    if collector.counts:
        _log.debug("email_candidates_dropped", page=page.url, **collector.counts)
    return tuple(
        EmailCandidate(email=email, source=source, evidence=evidence)
        for (email, source), evidence in collector.found.items()
    )


def extract_emails(doc: PageDoc) -> tuple[EmailCandidate, ...]:
    """Return validated, junk-filtered email candidates of ``doc``, one per (address, source).

    Pure and deterministic; never raises on malformed HTML.
    """
    return emails_from_parsed(parse_page(doc))
