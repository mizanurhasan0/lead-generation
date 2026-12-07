"""HTML parsing into a ``ParsedPage`` (04-enrich.md section 0). The only file using selectolax.

selectolax (lexbor engine, MIT) is chosen over lxml because it is several times faster on the
large, malformed pages the crawler sees, needs no system libraries, and follows the HTML5
parsing algorithm, so text and regions match what a browser shows.
"""

import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser, LexborNode

from leadatlas.domain import PageDoc
from leadatlas.enrich.extract.dom_guard import cap_html
from leadatlas.enrich.extract.jsonld import collect_jsonld
from leadatlas.enrich.extract.page import Anchor, LinkTag, MarkedElement, MetaTag, ParsedPage

_SKIP = frozenset({"script", "style", "noscript", "template", "svg", "textarea", "select"})
_INLINE = frozenset(
    [
        "a",
        "abbr",
        "b",
        "bdi",
        "bdo",
        "code",
        "em",
        "font",
        "i",
        "label",
        "mark",
        "small",
        "span",
        "strong",
        "sub",
        "sup",
        "u",
        "wbr",
    ]
)
_MARK_ATTRS = ("data-cfemail", "data-email", "data-mail", "data-user", "data-domain", "itemprop")
_FOOTER_TOKENS = frozenset({"footer", "colophon"})
_NAV_TOKENS = frozenset({"nav", "navbar", "menu", "header", "topbar"})
_TOKEN_SPLIT = re.compile(r"[\s_-]+")
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_LINE_SPACE = re.compile(r"[^\S\n]+")
_CONTEXT_CHARS = 200
_ANCHOR_TEXT_CHARS = 200
_ELEMENT_TEXT_CHARS = 320
_SLICE_CHARS = 2_000


def collapse(text: str) -> str:
    """Collapse whitespace runs to one space and strip."""
    return " ".join(text.split())


def _tokens(attrs: dict[str, str | None]) -> set[str]:
    raw = f"{attrs.get('id') or ''} {attrs.get('class') or ''}".lower()
    return {token for token in _TOKEN_SPLIT.split(raw) if token}


def _is_hidden(attrs: dict[str, str | None]) -> bool:
    return "hidden" in attrs or bool(_HIDDEN_STYLE.search(attrs.get("style") or ""))


@dataclass(frozen=True, slots=True)
class _Ctx:
    footer: bool = False
    nav: bool = False
    body: bool = False
    block: int = -1


@dataclass(slots=True)
class _Exit:
    tag: str
    ctx: _Ctx
    spans: tuple[int, ...]


@dataclass(slots=True)
class _Walker:
    pieces: list[str] = field(default_factory=list)
    pos: int = 0
    spaced: tuple[list[str], list[str]] = field(default_factory=lambda: ([], []))
    joined: tuple[list[str], list[str]] = field(default_factory=lambda: ([], []))
    spans: list[list[int]] = field(default_factory=list)
    anchors: list[tuple[dict[str, str | None], str, _Ctx, int]] = field(default_factory=list)
    marked: list[tuple[dict[str, str | None], str, _Ctx, int]] = field(default_factory=list)
    meta: list[MetaTag] = field(default_factory=list)
    links: list[LinkTag] = field(default_factory=list)
    jsonld: list[str] = field(default_factory=list)
    title: str | None = None
    base_href: str | None = None

    def _emit(self, text: str, ctx: _Ctx, *, joined: str | None = None) -> None:
        self.pieces.append(text)
        self.pos += len(text)
        self.spaced[ctx.footer].append(text)
        if joined is not None:
            self.joined[ctx.footer].append(joined)

    def _open_span(self) -> int:
        self.spans.append([self.pos, self.pos])
        return len(self.spans) - 1

    def walk(self, root: LexborNode) -> None:
        stack: list[tuple[LexborNode, _Ctx] | _Exit] = [(root, _Ctx())]
        while stack:
            item = stack.pop()
            if isinstance(item, _Exit):
                self._exit(item)
                continue
            node, ctx = item
            tag = node.tag or ""
            if tag == "-text":
                if ctx.body:
                    text = node.text_content or ""
                    self._emit(text, ctx, joined=text)
                continue
            if not tag or tag[0] in "-_#!":
                continue
            child_ctx = self._enter(node, tag, ctx)
            if child_ctx is None:
                continue
            spans = self._spans_for(node, tag, child_ctx)
            if spans and tag not in _INLINE:
                child_ctx = _Ctx(child_ctx.footer, child_ctx.nav, child_ctx.body, spans[0])
            stack.append(_Exit(tag, child_ctx, spans))
            children: list[tuple[LexborNode, _Ctx]] = []
            child = node.child
            while child is not None:
                children.append((child, child_ctx))
                child = child.next
            stack.extend(reversed(children))

    def _enter(self, node: LexborNode, tag: str, ctx: _Ctx) -> _Ctx | None:
        attrs = node.attributes
        self._head_element(node, tag, attrs)
        if tag in _SKIP or _is_hidden(attrs):
            return None
        tokens = _tokens(attrs)
        role = (attrs.get("role") or "").lower()
        footer = (
            ctx.footer or tag == "footer" or role == "contentinfo" or bool(tokens & _FOOTER_TOKENS)
        )
        nav = (
            ctx.nav
            or tag in {"nav", "header"}
            or role in {"navigation", "banner"}
            or bool(tokens & _NAV_TOKENS)
        )
        new = _Ctx(footer, nav, ctx.body or tag == "body", ctx.block)
        self._boundary(tag, new)
        return new

    def _boundary(self, tag: str, ctx: _Ctx) -> None:
        if not ctx.body:
            return
        joined = None if tag in _INLINE else "\n"
        self._emit(" ", ctx, joined=joined)

    def _spans_for(self, node: LexborNode, tag: str, ctx: _Ctx) -> tuple[int, ...]:
        attrs = node.attributes
        spans: list[int] = []
        if tag not in _INLINE:
            spans.append(self._open_span())
        if tag in {"a", "area"} and attrs.get("href") is not None:
            span = self._open_span()
            self.anchors.append((attrs, tag, ctx, span))
            spans.append(span)
        if any(name in attrs for name in _MARK_ATTRS):
            span = self._open_span()
            self.marked.append((attrs, tag, ctx, span))
            spans.append(span)
        return tuple(spans)

    def _exit(self, item: _Exit) -> None:
        for span in item.spans:
            self.spans[span][1] = self.pos
        self._boundary(item.tag, item.ctx)

    def _head_element(self, node: LexborNode, tag: str, attrs: dict[str, str | None]) -> None:
        if tag == "title" and self.title is None:
            self.title = collapse(node.text() or "") or None
        elif tag == "meta":
            key = attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or ""
            equiv = (attrs.get("http-equiv") or "").lower()
            if key or equiv:
                content = attrs.get("content") or ""
                self.meta.append(MetaTag(key.strip().lower(), content.strip(), equiv))
        elif tag == "link" and attrs.get("href"):
            rel = tuple((attrs.get("rel") or "").lower().split())
            self.links.append(LinkTag(rel, (attrs.get("href") or "").strip()))
        elif tag == "base" and self.base_href is None and attrs.get("href"):
            self.base_href = (attrs.get("href") or "").strip()
        elif tag == "script" and (attrs.get("type") or "").strip().lower() == (
            "application/ld+json"
        ):
            self.jsonld.append(node.text() or "")


def _slice(text: str, span: list[int], limit: int) -> str:
    start, end = span
    return collapse(text[start : min(end, start + _SLICE_CHARS)])[:limit]


def _joined_text(pieces: list[str]) -> str:
    lines = (_LINE_SPACE.sub(" ", line).strip() for line in "".join(pieces).split("\n"))
    return "\n".join(line for line in lines if line)


def parse_page(doc: PageDoc) -> ParsedPage:
    """Parse ``doc`` once into the structure every extractor reads. Never raises on bad HTML."""
    walker = _Walker()
    root = LexborHTMLParser(cap_html(doc.html.replace("\x00", ""))).root
    if root is not None:
        walker.walk(root)
    text = "".join(walker.pieces)

    def context(ctx: _Ctx) -> str:
        return _slice(text, walker.spans[ctx.block], _CONTEXT_CHARS) if ctx.block >= 0 else ""

    anchors = tuple(
        Anchor(
            href=(attrs.get("href") or "").strip(),
            text=_slice(text, walker.spans[span], _ANCHOR_TEXT_CHARS),
            tag=tag,
            in_footer=ctx.footer,
            in_nav=ctx.nav,
            download="download" in attrs,
            context=context(ctx),
        )
        for attrs, tag, ctx, span in walker.anchors
    )
    elements = tuple(
        MarkedElement(
            tag=tag,
            attrs=tuple((k, v.strip()) for k, v in attrs.items() if v is not None),
            text=_slice(text, walker.spans[span], _ELEMENT_TEXT_CHARS),
            in_footer=ctx.footer,
            context=context(ctx),
        )
        for attrs, tag, ctx, span in walker.marked
    )
    return ParsedPage(
        url=doc.url,
        is_homepage=doc.is_homepage,
        page_kind=doc.page_kind,
        html=doc.html,
        title=walker.title,
        spaced_main=collapse("".join(walker.spaced[0])),
        spaced_footer=collapse("".join(walker.spaced[1])),
        joined_main=_joined_text(walker.joined[0]),
        joined_footer=_joined_text(walker.joined[1]),
        anchors=anchors,
        elements=elements,
        meta=tuple(walker.meta),
        links=tuple(walker.links),
        jsonld=collect_jsonld(walker.jsonld),
        base_href=walker.base_href,
    )
