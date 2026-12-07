"""The parsed form of one page shared by every extractor (04-enrich.md sections 0 and 6)."""

from dataclasses import dataclass, field

from leadatlas.domain import PageKind


@dataclass(frozen=True, slots=True)
class Anchor:
    """One ``<a href>`` or ``<area href>`` element (raw href, not resolved)."""

    href: str
    text: str
    """Visible label, whitespace collapsed, at most 200 chars."""
    tag: str
    in_footer: bool
    in_nav: bool
    download: bool
    context: str
    """Text of the closest block ancestor, first 200 chars (vendor-credit test)."""


@dataclass(frozen=True, slots=True)
class MarkedElement:
    """An element carrying an attribute the extractors read (``data-cfemail``, ``itemprop`` ...)."""

    tag: str
    attrs: tuple[tuple[str, str], ...]
    text: str
    """Visible text of the element, collapsed, at most 320 chars."""
    in_footer: bool
    context: str

    def attr(self, name: str) -> str | None:
        """Return the value of attribute ``name`` or ``None``."""
        for key, value in self.attrs:
            if key == name:
                return value
        return None


@dataclass(frozen=True, slots=True)
class MetaTag:
    """A ``<meta>`` element; ``key`` is the lower-cased ``name``, ``property`` or ``itemprop``."""

    key: str
    content: str
    http_equiv: str = ""


@dataclass(frozen=True, slots=True)
class LinkTag:
    """A ``<link>`` element with its lower-cased ``rel`` tokens."""

    rel: tuple[str, ...]
    href: str


@dataclass(frozen=True, slots=True)
class JsonLdValues:
    """Values collected from JSON-LD blocks, ``Person`` nodes and review subtrees skipped."""

    emails: tuple[str, ...] = ()
    telephones: tuple[str, ...] = ()
    same_as: tuple[str, ...] = ()
    names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedPage:
    """A page parsed once by ``parse_page`` and read by every extractor.

    Text comes in two flattenings (section 0): ``spaced`` inserts a space at every element
    boundary; ``joined`` glues inline elements and puts block elements on their own lines.
    Each flattening is split into the footer region and the rest (``main``).
    """

    url: str
    is_homepage: bool
    page_kind: PageKind
    html: str
    title: str | None
    spaced_main: str
    spaced_footer: str
    joined_main: str
    joined_footer: str
    anchors: tuple[Anchor, ...]
    elements: tuple[MarkedElement, ...]
    meta: tuple[MetaTag, ...]
    links: tuple[LinkTag, ...]
    jsonld: JsonLdValues
    base_href: str | None = None
    _lowered: str = field(default="", repr=False, compare=False)

    @property
    def visible_text(self) -> str:
        """Return the spaced visible text of the whole page."""
        return f"{self.spaced_main} {self.spaced_footer}".strip()

    def position_of(self, *needles: str) -> int:
        """Return the smallest HTML offset of any needle (case-insensitive), else ``len(html)``."""
        lowered = self.html_lower
        found = [lowered.find(n.lower()) for n in needles if n]
        hits = [index for index in found if index >= 0]
        return min(hits) if hits else len(self.html)

    @property
    def html_lower(self) -> str:
        """The page HTML in lower case (computed once)."""
        cached = self._lowered
        if not cached:
            cached = self.html.lower()
            object.__setattr__(self, "_lowered", cached)
        return cached

    def meta_content(self, key: str) -> str | None:
        """Return the content of the first ``<meta>`` whose key is ``key`` (lower case)."""
        for tag in self.meta:
            if tag.key == key:
                return tag.content
        return None
