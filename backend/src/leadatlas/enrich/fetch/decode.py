"""Content-type gate, HTML sniffing and charset decoding (04-enrich.md section 1.6)."""

import codecs
import re

import charset_normalizer

HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
TEXT_TYPES = frozenset({"text/plain"})
SNIFF_BYTES = 512
META_SCAN_BYTES = 4_096
GUESS_BYTES = 200_000
_SNIFF_MARKERS = (b"<!doctype html", b"<html", b"<head", b"<body")
_BOMS = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
# Servers label windows-1252 pages as latin-1 or ascii; browsers read them as windows-1252.
_WINDOWS_1252_ALIASES = frozenset(
    {"iso-8859-1", "iso8859-1", "latin1", "latin-1", "ascii", "us-ascii"}
)
_NOT_PAGE_CODECS = frozenset(
    {"idna", "punycode", "unicode-escape", "raw-unicode-escape", "undefined", "utf-7"}
)
_CHARSET_PARAM = re.compile(r"charset\s*=\s*[\"']?([A-Za-z0-9._:-]{1,40})", re.IGNORECASE)
_META_CHARSET = re.compile(rb"<meta[^>]{0,500}?charset\s*=\s*[\"']?([A-Za-z0-9._:-]{1,40})", re.I)


def media_type(content_type: str | None) -> str | None:
    """Return the lower-case media type without parameters, or ``None`` when absent."""
    if content_type is None:
        return None
    value = content_type.split(";", 1)[0].strip().lower()
    return value or None


def is_html_type(content_type: str | None) -> bool:
    """Return whether the header names an HTML media type (parameters ignored)."""
    return media_type(content_type) in HTML_TYPES


def sniff_html(head: bytes) -> bool:
    """Return whether the first bytes look like HTML after an optional BOM and whitespace."""
    data = head[:SNIFF_BYTES]
    for bom, _ in _BOMS:
        if data.startswith(bom):
            data = data[len(bom) :]
            break
    return data.lstrip().lower().startswith(_SNIFF_MARKERS)


def _known_codec(name: str) -> str | None:
    label = name.strip().lower()
    if label in _WINDOWS_1252_ALIASES:
        return "windows-1252"
    try:
        info = codecs.lookup(label)
    except LookupError:
        return None
    # Only real text encodings: no binary transforms (zlib, base64, rot13) and none of the
    # codecs that ignore errors="replace" or interpret escapes.
    if not getattr(info, "_is_text_encoding", True) or info.name in _NOT_PAGE_CODECS:
        return None
    return str(info.name)


def charset_from_header(content_type: str | None) -> str | None:
    """Return the codec named by the ``charset`` parameter when Python knows it."""
    if content_type is None:
        return None
    match = _CHARSET_PARAM.search(content_type)
    return _known_codec(match.group(1)) if match else None


def charset_from_meta(body: bytes) -> str | None:
    """Return the codec declared by a ``<meta>`` tag within the first 4,096 bytes."""
    match = _META_CHARSET.search(body[:META_SCAN_BYTES])
    return _known_codec(match.group(1).decode("ascii", "replace")) if match else None


def _guess(body: bytes) -> str | None:
    best = charset_normalizer.from_bytes(body[:GUESS_BYTES]).best()
    return _known_codec(best.encoding) if best is not None else None


def decode_html(body: bytes, content_type: str | None) -> str:
    """Decode a page body by the first applicable rule of 1.6 step 4; never raises."""
    text = _decode(body, content_type)
    return text.replace("\x00", "")


def _decode(body: bytes, content_type: str | None) -> str:
    for bom, codec in _BOMS:
        if body.startswith(bom):
            return body[len(bom) :].decode(codec, errors="replace")
    try:
        return body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        pass
    chosen = charset_from_header(content_type) or charset_from_meta(body) or _guess(body)
    try:
        return body.decode(chosen or "windows-1252", errors="replace")
    except (LookupError, UnicodeError):
        return body.decode("windows-1252", errors="replace")


def cut_at_last_tag_end(text: str) -> str:
    """Return ``text`` cut back to its last ``>`` so no half tag or text node is parsed."""
    end = text.rfind(">")
    return text[: end + 1] if end >= 0 else ""
