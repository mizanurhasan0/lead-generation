"""Linear-time email scanning of visible text and de-obfuscation (04-enrich.md section 6.1).

The scanner anchors on each ``@`` and expands with bounded steps (local part at most 64
chars back, domain at most 255 chars forward), so its cost is linear in the text length.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from leadatlas.enrich.extract.email_filters import validate_email
from leadatlas.enrich.extract.lists import ROLE_LOCALS

MAX_SCAN_CHARS = 1_500_000
MAX_TOKEN_CHARS = 320
MAX_LOCAL_SCAN = 64
MAX_HITS = 2_000
"""Raw hits examined per scanned text; far above the 200 candidates kept per page."""
EMAIL_LABEL_WINDOW = 30
_MIN_BARE_LABELS = 2  # at least one " dot " is required

_WHITESPACE_RUNS = re.compile(r"(\s+)")
_LOCAL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-")
_DOMAIN = re.compile(r"[A-Za-z0-9.-]{1,255}")
_LOCAL_TRIM = "._%+-"

# The fullwidth signs are exactly the obfuscation being decoded.
_FULLWIDTH = str.maketrans({"＠": "@", "．": ".", "。": "."})  # noqa: RUF001
_BRACKET_AT = re.compile(
    r" ?[\[({<] ?(?:at|ät|@|arobase|arroba|chiocciola) ?[\])}>] ?", re.IGNORECASE
)
_BRACKET_DOT = re.compile(
    r" ?[\[({<] ?(?:dot|punkt|point|punto|ponto|\.) ?[\])}>] ?", re.IGNORECASE
)
_WORD = re.compile(r"\S+")
_EMAIL_LABEL = re.compile(r"(?:e-mail|email|mail|correo|courriel|ইমেইল) ?[:-]", re.IGNORECASE)
_EDGE_PUNCT = ".,;:!?)(\"'"
_LOCAL_MARKS = frozenset("._+-0123456789")


@dataclass(frozen=True, slots=True)
class TextHit:
    """A raw scanner hit (case preserved) and its start offset in the scanned text."""

    raw: str
    start: int


def prepare_text(text: str) -> str:
    """Apply the length guards: cap at ``MAX_SCAN_CHARS`` and blank over-long tokens."""
    parts = _WHITESPACE_RUNS.split(text[:MAX_SCAN_CHARS])
    return "".join(
        " " if len(part) > MAX_TOKEN_CHARS and not part.isspace() else part for part in parts
    )


def scan_emails(text: str) -> Iterator[TextHit]:
    """Yield every ``local@domain`` shaped run in ``text`` (unvalidated)."""
    at = text.find("@")
    hits = 0
    while at != -1:
        start = at
        floor = max(0, at - MAX_LOCAL_SCAN)
        while start > floor and text[start - 1] in _LOCAL_CHARS:
            start -= 1
        match = _DOMAIN.match(text, at + 1)
        local = text[start:at].lstrip(_LOCAL_TRIM)
        if local and match:
            domain = match.group().rstrip(".-")
            if "." in domain:
                yield TextHit(f"{local}@{domain}", at - len(local))
                hits += 1
                if hits >= MAX_HITS:
                    return
        at = text.find("@", at + 1)


def deobfuscate(text: str) -> str:
    """Replace fullwidth signs and bracketed at/dot forms (``info [at] site (dot) com``)."""
    text = text.translate(_FULLWIDTH)
    text = _BRACKET_AT.sub("@", text)
    return _BRACKET_DOT.sub(".", text)


def _label_before(line: str, start: int) -> bool:
    window = line[max(0, start - EMAIL_LABEL_WINDOW) : start]
    return _EMAIL_LABEL.search(window) is not None


def _bare_at(words: list[re.Match[str]], index: int) -> tuple[str, int] | None:
    """Parse ``<local> at <label> (dot <label>)+`` starting at the word ``at`` at ``index``."""
    labels = [words[index + 1].group()] if index + 1 < len(words) else []
    cursor = index + 2
    while cursor + 1 < len(words) and words[cursor].group().lower() == "dot":
        labels.append(words[cursor + 1].group())
        cursor += 2
    if len(labels) < _MIN_BARE_LABELS:
        return None
    labels[-1] = labels[-1].rstrip(_EDGE_PUNCT)
    local = words[index - 1].group().lstrip(_EDGE_PUNCT)
    return f"{local}@{'.'.join(labels)}", cursor - 1


def _address_like(local: str) -> bool:
    """Whole-line rule: the local part must read as a mailbox, not as a sentence's first word.

    It must be written in lower case and be a role word or carry a separator or digit
    (``info at``, ``k.rahman at``); ``Shop at acme dot com`` is a sentence.
    """
    if local != local.lower() or not local[:1].isalpha():
        return False
    return local in ROLE_LOCALS or any(c in _LOCAL_MARKS for c in local)


def scan_bare_words(text: str) -> Iterator[TextHit]:
    """Yield validated ``local at domain dot tld`` addresses that pass the full-match guard.

    The guard needs an email label ending within 30 chars before the address, or the
    address being the whole line with a mailbox-like local part. Offsets are relative to
    ``text``.
    """
    offset = 0
    for line in text[:MAX_SCAN_CHARS].split("\n"):
        words = list(_WORD.finditer(line))
        for index in range(1, len(words) - 1):
            if words[index].group().lower() != "at":
                continue
            parsed = _bare_at(words, index)
            if parsed is None:
                continue
            raw, last = parsed
            address = validate_email(raw)
            start = words[index - 1].start()
            whole_line = index == 1 and last == len(words) - 1 and _address_like(words[0].group())
            if address and (whole_line or _label_before(line, start)):
                yield TextHit(address, offset + start)
        offset += len(line) + 1
