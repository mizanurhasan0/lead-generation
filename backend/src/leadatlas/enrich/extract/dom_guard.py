"""Linear pre-scan that caps nesting depth and tag count before HTML parsing.

lexbor's tree building is quadratic in the depth of open elements, so a page with 100k+
unclosed nested tags would take minutes. The scan cuts the HTML at the start of the tag that
exceeds either cap; everything before the cut is parsed normally.
"""

import re

MAX_DOM_DEPTH = 1024
MAX_TAGS = 200_000
_TAG = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9-]{0,31})")
_VOID = frozenset(
    [
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    ]
)
_OPTIONAL_END = frozenset(
    [
        "p",
        "li",
        "dt",
        "dd",
        "option",
        "optgroup",
        "tr",
        "td",
        "th",
        "thead",
        "tbody",
        "tfoot",
        "caption",
        "colgroup",
        "rb",
        "rt",
        "rp",
    ]
)
_RAW_TEXT = frozenset({"script", "style", "textarea", "title", "xmp", "noscript", "template"})


def cap_html(html: str) -> str:
    """Return ``html`` cut before the first tag that nests deeper than ``MAX_DOM_DEPTH`` or
    is the ``MAX_TAGS``-th tag; unchanged when neither cap is reached."""
    depth = tags = pos = 0
    next_gt = -1
    while (match := _TAG.search(html, pos)) is not None:
        tags += 1
        closing, name = match.group(1), match.group(2).lower()
        if next_gt < match.end():
            next_gt = html.find(">", match.end())
        if next_gt == -1:
            break
        self_closing = html[next_gt - 1] == "/"
        tracked = name not in _VOID and name not in _OPTIONAL_END and not self_closing
        if closing:
            depth = max(0, depth - 1) if tracked else depth
        elif tracked:
            depth += 1
        if depth > MAX_DOM_DEPTH or tags > MAX_TAGS:
            return html[: match.start()]
        pos = next_gt + 1
        if not closing and name in _RAW_TEXT:
            end = _find_close(html, name, pos)
            if end == -1:
                break
            pos = end
    return html


def _find_close(html: str, name: str, start: int) -> int:
    """Index of the closing tag of a raw-text element, case-insensitive, or -1."""
    pattern = re.compile(rf"</{name}\b", re.IGNORECASE)
    match = pattern.search(html, start)
    return match.start() if match else -1
