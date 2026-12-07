"""Evidence and candidate types produced by the extractors (04-enrich.md section 6)."""

from dataclasses import dataclass, replace
from enum import StrEnum

from leadatlas.domain import PageKind, SocialPlatform


class EmailSource(StrEnum):
    """Where on a page an email address was found."""

    MAILTO = "mailto"
    TEXT = "text"
    JSONLD = "jsonld"
    ATTR = "attr"
    CFEMAIL = "cfemail"
    DEOBFUSCATED = "deobfuscated"


class PhoneSource(StrEnum):
    """Where on a page a phone number was found."""

    TEL_HREF = "tel_href"
    WHATSAPP = "whatsapp"
    JSONLD = "jsonld"
    TEXT = "text"


class SocialSource(StrEnum):
    """Where on a page a social profile link was found."""

    ANCHOR = "anchor"
    JSONLD = "jsonld"
    META = "meta"
    RAW_HTML = "raw_html"


@dataclass(frozen=True, slots=True)
class Evidence:
    """One sighting of a value on one page."""

    page_url: str
    page_kind: PageKind
    is_homepage: bool
    from_href: bool = False
    """Found in a ``mailto:``/``tel:``/anchor ``href`` rather than in text."""
    in_footer: bool = False
    in_structured: bool = False
    """Found in JSON-LD or microdata."""
    in_credit: bool = False
    """Found in a vendor-credit context ("website by ...")."""
    labelled: bool = False
    """Phones only: a phone label precedes the number."""
    position: int = 0
    """Document position: offset of the value's first occurrence in the page HTML (the HTML
    length when it does not occur literally, e.g. decoded or split values)."""

    def merge(self, other: "Evidence") -> "Evidence":
        """Return this evidence with the boolean flags of ``other`` OR-ed in."""
        return Evidence(
            page_url=self.page_url,
            page_kind=self.page_kind,
            is_homepage=self.is_homepage,
            from_href=self.from_href or other.from_href,
            in_footer=self.in_footer or other.in_footer,
            in_structured=self.in_structured or other.in_structured,
            in_credit=self.in_credit or other.in_credit,
            labelled=self.labelled or other.labelled,
            position=min(self.position, other.position),
        )

    def at(self, position: int) -> "Evidence":
        """Return this evidence at document ``position``."""
        return replace(self, position=position)


@dataclass(frozen=True, slots=True)
class EmailCandidate:
    """A validated, lower-cased email address seen on one page."""

    email: str
    source: EmailSource
    evidence: Evidence


@dataclass(frozen=True, slots=True)
class PhoneCandidate:
    """A valid phone number in E.164 form seen on one page.

    ``region`` is the number's region. ``international`` is true when the number was written
    in international form or came from an href or structured source; a national-form text
    number is kept only under the acceptance rule A2, checked by the ranking.
    """

    e164: str
    region: str
    source: PhoneSource
    evidence: Evidence
    international: bool = True


@dataclass(frozen=True, slots=True)
class SocialCandidate:
    """A business social profile in canonical form seen on one page."""

    platform: SocialPlatform
    url: str
    handle: str
    source: SocialSource
    evidence: Evidence
