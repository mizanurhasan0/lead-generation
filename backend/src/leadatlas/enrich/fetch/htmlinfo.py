"""A small, dependency-free page scan for the crawl policy (04-enrich.md sections 0, 2, 4, 5).

It extracts only what the fetcher, renderer and crawler need: visible text, title and meta
tags, anchors with their footer/nav region, soft-redirect hints and the JSON-LD names and
phones used by the wrong-website guard. Contact extraction lives in ``enrich.extract`` (T1.4).
"""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser

MAX_JSONLD_CHARS = 200_000
MAX_JSONLD_DEPTH = 12
MAX_JSONLD_NODES = 5_000
# Deeper JSON is never useful JSON-LD and would exhaust the parser's recursion limit.
MAX_JSONLD_NESTING = 64
# Parse-cost bounds for hostile or deeply nested markup: input size, element count, stack depth.
MAX_SCAN_CHARS = 2_200_000
MAX_TAGS = 60_000
MAX_DEPTH = 256
_WS = re.compile(r"\s+")
_TOKEN_SPLIT = re.compile(r"[\s_-]+")
_VOID = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
    "source", "track", "wbr", "frame", "keygen",
})  # fmt: skip
_SKIP_TEXT = frozenset({
    "script", "style", "noscript", "template", "svg", "textarea", "select", "head", "title",
})  # fmt: skip
_FOOTER_TOKENS = frozenset({"footer", "colophon"})
_NAV_TOKENS = frozenset({"nav", "navbar", "menu", "header", "topbar"})
_SKIPPED_JSONLD_KEYS = frozenset({"author", "creator", "review", "reviews", "comment"})


def collapse(text: str) -> str:
    """Collapse whitespace runs to one space and strip the ends."""
    return _WS.sub(" ", text).strip()


@dataclass(frozen=True, slots=True)
class Anchor:
    """One ``<a href>`` or ``<area href>`` in document order."""

    href: str
    label: str
    in_footer: bool
    in_nav: bool
    download: bool


@dataclass(slots=True)
class PageInfo:
    """What the crawl policy reads from one HTML page."""

    title: str | None = None
    meta: dict[str, str] = field(default_factory=dict)
    base_href: str | None = None
    anchors: list[Anchor] = field(default_factory=list)
    text: str = ""
    noscript_text: str = ""
    refresh: str | None = None
    frames: list[str] = field(default_factory=list)
    iframes: list[str] = field(default_factory=list)
    jsonld_names: list[str] = field(default_factory=list)
    jsonld_phones: list[str] = field(default_factory=list)
    script_count: int = 0

    @property
    def tel_hrefs(self) -> list[str]:
        """Return every ``tel:`` href, scheme removed."""
        return [a.href.strip()[4:] for a in self.anchors if a.href.strip().lower()[:4] == "tel:"]


@dataclass(slots=True)
class _Frame:
    tag: str
    footer: bool
    nav: bool
    skip: bool
    noscript: bool


def _tokens(attrs: dict[str, str]) -> set[str]:
    raw = f"{attrs.get('id', '')} {attrs.get('class', '')}".lower()
    return {t for t in _TOKEN_SPLIT.split(raw) if t}


def _is_hidden(attrs: dict[str, str]) -> bool:
    style = attrs.get("style", "").replace(" ", "").lower()
    return "hidden" in attrs or "display:none" in style or "visibility:hidden" in style


class _Scanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.info = PageInfo()
        self._stack: list[_Frame] = []
        self._open: dict[str, int] = {}  # tag name -> frames of that name on the stack
        self._tags = 0
        self._text: list[str] = []
        self._noscript: list[str] = []
        self._title: list[str] | None = None
        self._anchor: tuple[dict[str, str], list[str], _Frame] | None = None
        self._jsonld: list[str] | None = None

    def _top(self) -> _Frame:
        return self._stack[-1] if self._stack else _Frame("", False, False, False, False)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tags += 1
        if self._tags > MAX_TAGS:
            return
        values = {k.lower(): (v or "") for k, v in attrs}
        values.update({k.lower(): "" for k, v in attrs if v is None})
        self._text.append(" ")
        frame = self._frame(tag, values)
        self._element(tag, values, frame)
        if tag not in _VOID and len(self._stack) < MAX_DEPTH:
            self._stack.append(frame)
            self._open[tag] = self._open.get(tag, 0) + 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tags += 1
        if self._tags > MAX_TAGS:
            return
        values = {k.lower(): (v or "") for k, v in attrs}
        self._element(tag, values, self._frame(tag, values))

    def _frame(self, tag: str, attrs: dict[str, str]) -> _Frame:
        parent = self._top()
        role = attrs.get("role", "").lower()
        tokens = _tokens(attrs)
        footer = parent.footer or tag == "footer" or role == "contentinfo"
        nav = parent.nav or tag in {"nav", "header"} or role in {"navigation", "banner"}
        return _Frame(
            tag=tag,
            footer=footer or bool(tokens & _FOOTER_TOKENS),
            nav=nav or bool(tokens & _NAV_TOKENS),
            skip=parent.skip or tag in _SKIP_TEXT or _is_hidden(attrs),
            noscript=parent.noscript or tag == "noscript",
        )

    def _element(self, tag: str, attrs: dict[str, str], frame: _Frame) -> None:
        info = self.info
        if tag in {"a", "area"} and "href" in attrs:
            self._close_anchor()
            self._anchor = (attrs, [], frame)
            if tag == "area":
                self._close_anchor()
        elif tag == "title" and self._title is None and info.title is None:
            self._title = []
        elif tag == "meta":
            self._meta(attrs)
        elif tag == "base" and info.base_href is None and attrs.get("href"):
            info.base_href = attrs["href"]
        elif tag == "frame" and attrs.get("src"):
            info.frames.append(attrs["src"])
        elif tag == "iframe" and attrs.get("src"):
            info.iframes.append(attrs["src"])
        elif tag == "script":
            info.script_count += 1
            if attrs.get("type", "").lower().strip() == "application/ld+json":
                self._jsonld = []

    def _meta(self, attrs: dict[str, str]) -> None:
        key = (attrs.get("name") or attrs.get("property") or "").lower().strip()
        if key and key not in self.info.meta:
            self.info.meta[key] = attrs.get("content", "")
        if attrs.get("http-equiv", "").lower() == "refresh" and self.info.refresh is None:
            self.info.refresh = attrs.get("content", "")

    def handle_endtag(self, tag: str) -> None:
        self._text.append(" ")
        if tag in {"a", "area"}:
            self._close_anchor()
        elif tag == "title" and self._title is not None:
            self.info.title = collapse("".join(self._title))
            self._title = None
        elif tag == "script" and self._jsonld is not None:
            _read_jsonld("".join(self._jsonld), self.info)
            self._jsonld = None
        # An end tag with no open element of that name costs O(1); otherwise frames are popped
        # down to it, and each frame is pushed and popped once (amortised O(1)).
        if not self._open.get(tag):
            return
        while self._stack:
            popped = self._stack.pop()
            self._open[popped.tag] -= 1
            if popped.tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._jsonld is not None:
            self._jsonld.append(data)
            return
        if self._title is not None:
            self._title.append(data)
        frame = self._top()
        if frame.noscript:
            self._noscript.append(data)
        if frame.skip:
            return
        self._text.append(data)
        if self._anchor is not None:
            self._anchor[1].append(data)

    def _close_anchor(self) -> None:
        if self._anchor is None:
            return
        attrs, label, frame = self._anchor
        self._anchor = None
        self.info.anchors.append(
            Anchor(attrs["href"], collapse("".join(label)), frame.footer, frame.nav,
                   "download" in attrs)
        )  # fmt: skip

    def finish(self) -> PageInfo:
        self.close()
        self._close_anchor()
        if self._title is not None:
            self.info.title = collapse("".join(self._title))
        self.info.text = collapse("".join(self._text))
        self.info.noscript_text = collapse(" ".join(self._noscript))
        return self.info


def scan_html(html: str) -> PageInfo:
    """Scan ``html`` once; malformed markup is tolerated and never raises.

    Cost is bounded: only the first ``MAX_SCAN_CHARS`` are read, elements after ``MAX_TAGS`` are
    ignored and nesting deeper than ``MAX_DEPTH`` inherits its ancestor's region flags.
    """
    scanner = _Scanner()
    scanner.feed(html[:MAX_SCAN_CHARS])
    return scanner.finish()


def _nesting(raw: str) -> int:
    """Return the deepest bracket nesting, ignoring strings only roughly (an upper bound)."""
    depth = deepest = 0
    for char in raw:
        if char in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif char in "]}":
            depth -= 1
    return deepest


def _read_jsonld(raw: str, info: PageInfo) -> None:
    if len(raw) > MAX_JSONLD_CHARS or _nesting(raw) > MAX_JSONLD_NESTING:
        return
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # invalid or too deep for the parser: no JSON-LD
        return
    for key, value in _walk(data):
        if key in {"name", "legalName", "alternateName"}:
            info.jsonld_names.append(value)
        elif key == "telephone":
            info.jsonld_phones.append(value)


def _walk(data: object) -> Iterator[tuple[str, str]]:
    """Yield (key, string value) pairs, skipping Person nodes and personal sub-trees."""
    budget = [MAX_JSONLD_NODES]

    def visit(node: object, depth: int) -> Iterator[tuple[str, str]]:
        budget[0] -= 1
        if depth > MAX_JSONLD_DEPTH or budget[0] < 0:
            return
        if isinstance(node, list):
            for item in node:
                yield from visit(item, depth + 1)
        elif isinstance(node, dict):
            types = node.get("@type")
            if types == "Person" or (isinstance(types, list) and "Person" in types):
                return
            for key, value in node.items():
                if key in _SKIPPED_JSONLD_KEYS:
                    continue
                items = value if isinstance(value, list) else [value]
                for item in items:
                    if isinstance(item, str):
                        yield str(key), item
                    else:
                        yield from visit(item, depth + 1)

    yield from visit(data, 0)
